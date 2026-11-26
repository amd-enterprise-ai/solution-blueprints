# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Object detection + tracking service (open-vocabulary OmDet-Turbo + ByteTrack) on AMD GPU.

Endpoints:
- GET  /health              : model + the vocabulary used when a request names none.
- POST /track               : run tracking over an uploaded video, return per-track
                              summaries plus a result_id for fetching the annotated MP4.
- GET  /track/result/{id}   : stream the annotated MP4 for a completed /track call.

Detection is open-vocabulary: callers pass the object names they care about with each
request. A fixed-class detector can only answer with its training vocabulary, so anything
outside it comes back as the nearest wrong label rather than as no detection at all, which
is worse than silence for search and summary.

The video is uploaded over HTTP and the annotated result is fetched back over HTTP,
so this service shares no data volume with the app.
"""

import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections import Counter, defaultdict
from functools import lru_cache
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

import cv2
import numpy as np
import supervision as sv
import torch
import torchvision
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from trackers import ByteTrackTracker
from transformers import AutoModel, AutoProcessor, OmDetTurboForObjectDetection

_orig_nms = torchvision.ops.nms


def _nms_cpu(boxes, scores, iou_threshold):
    return _orig_nms(boxes.detach().cpu(), scores.detach().cpu(), iou_threshold).to(boxes.device)


def _gpu_nms_available() -> bool:
    if not torch.cuda.is_available():
        return False
    try:
        boxes = torch.tensor([[0.0, 0.0, 10.0, 10.0]], device="cuda")
        _orig_nms(boxes, torch.tensor([0.9], device="cuda"), 0.5)
        return True
    except Exception:
        return False


# Some ROCm torchvision builds register torchvision::nms for CPU only, which makes GPU
# detection fail outright. Probed, so a build with the GPU kernel keeps using it.
NMS_ON_CPU = not _gpu_nms_available()
if NMS_ON_CPU:
    torchvision.ops.nms = _nms_cpu
    torchvision.ops.boxes.nms = _nms_cpu


def _cpu_quota() -> Optional[int]:
    """CPUs the container's cgroup allows, or None when it sets no limit."""
    try:
        with open("/sys/fs/cgroup/cpu.max") as f:
            quota, period = f.read().split()
    except (OSError, ValueError):
        # cgroup v1 keeps the two values in separate files.
        try:
            with open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us") as f, open("/sys/fs/cgroup/cpu/cpu.cfs_period_us") as g:
                quota, period = f.read().strip(), g.read().strip()
        except OSError:
            return None
    if quota in ("max", "-1") or not quota.isdigit() or not period.isdigit():
        return None
    return max(1, int(quota) // int(period))


# A container limited to a few CPUs still sees every CPU on the host, and a thread pool sized
# for all of them spends the quota contending, which stalls preprocessing and box handling.
_quota = _cpu_quota()
if _quota:
    torch.set_num_threads(min(torch.get_num_threads(), _quota))

MODEL_NAME = os.environ.get("TRACK_MODEL", "omlab/omdet-turbo-swin-tiny-hf")
# The published checkpoint names its backbone in a form that makes every load ask the Hub
# whether that name is a repo, which fails without network access. The image build saves
# a copy here, under the model name, with the backbone config written out in full.
MODEL_DIR = os.environ.get("TRACK_MODEL_DIR", "/opt/models")
# Tracks start, and are matched first, on detections at least this confident. Weaker ones
# down to TRACK_LOW_CONF only extend tracks that already exist, which carries an id through
# occlusion and contact, where the detector is least sure of either object.
CONF = float(os.environ.get("TRACK_CONF", "0.5"))
LOW_CONF = float(os.environ.get("TRACK_LOW_CONF", "0.1"))
# Boxes overlapping more than this are one object whatever their labels, because the same
# object scores against several prompts at once ("mug" and "blue mug").
NMS_IOU = float(os.environ.get("TRACK_NMS_IOU", "0.5"))
# The detector scores related names ("mug", "blue mug", "shattered ceramic piece") almost
# alike. When a track's frames are split between names, this image-text model compares
# crops of it with each name, which separates colour and condition where the detector
# does not.
LABEL_MODEL = os.environ.get("TRACK_LABEL_MODEL", "openai/clip-vit-base-patch32")
# The detector sees a fixed square input, and scaling that up costs recall. Above the native
# size, each frame is also detected as overlapping tiles, so small or distant objects (e.g.
# aerial footage) reach the model larger: 1280 adds a 2x2 grid of tiles, each one detected
# like a frame of its own.
IMGSZ = int(os.environ.get("TRACK_IMGSZ", "640"))
BATCH = int(os.environ.get("TRACK_BATCH", "8"))
# Two tracks count as touching while the gap between their boxes is under this fraction of
# the larger box. Separation is measured on screen, where objects at different depths
# overlap without touching, so these are candidates for the caller to confirm and the
# thresholds below favour reporting too many over missing one.
CONTACT_GAP = float(os.environ.get("TRACK_CONTACT_GAP", "0.05"))
# Detections drop out exactly when two objects meet, because a detector tends to return one
# box for the pair once they overlap. Holding a run open across a gap this long keeps that
# from splitting a single event into runs too short to report.
CONTACT_EXPIRE_S = float(os.environ.get("TRACK_CONTACT_EXPIRE_S", "0.5"))
CONTACT_HOLD_S = float(os.environ.get("TRACK_CONTACT_HOLD_S", "0.15"))
# Track ids churn through an event, splitting one incident into consecutive runs.
CONTACT_MERGE_S = float(os.environ.get("TRACK_CONTACT_MERGE_S", "1.0"))
CONTACT_MAX = int(os.environ.get("TRACK_CONTACT_MAX", "20"))
# Used when a caller names no objects. The app normally sends a vocabulary drawn from the
# captions, so this is the floor for callers that have not indexed a video yet.
DEFAULT_VOCABULARY = [
    v.strip()
    for v in os.environ.get(
        "TRACK_VOCABULARY",
        "person,car,truck,bus,motorcycle,bicycle,van,traffic light,traffic cone,"
        "dog,cat,backpack,handbag,box,pallet,forklift,machine,tool",
    ).split(",")
    if v.strip()
]
DEVICE = os.environ.get("TRACK_DEVICE") or ("cuda:0" if torch.cuda.is_available() else "cpu")
# Annotated results are held here until the app fetches them over HTTP, then deleted.
_RESULTS_DIR = os.environ.get("TRACK_RESULTS_DIR", os.path.join(tempfile.gettempdir(), "track-results"))
_RESULT_TTL_S = float(os.environ.get("TRACK_RESULT_TTL_S", "3600"))

# A box reaching within this fraction of every edge of the frame names the scene ("road",
# "floor") rather than something in it, and as a track it would touch every other object.
_SCENE_MARGIN = 0.02
# A name counts as a candidate for a track once it wins this share of the track's frames,
# and each candidate is compared against this many crops spread over the track.
_LABEL_SHARE = 0.1
_LABEL_CROPS = 6
# Overlap between neighbouring tiles, so an object cut by one tile's edge is whole in the next.
_TILE_OVERLAP = 0.2
# A tile box this close to an edge shared with another tile is likely cut off there; the
# neighbouring tile or the full-frame pass sees the whole object.
_TILE_EDGE_PX = 4
# ByteTrack settings: a lost track survives this many frames at 30 fps, a match needs this
# much overlap with the predicted box, and a track is reported once it has been matched on
# this many consecutive frames.
_LOST_TRACK_FRAMES = 30
_MATCH_IOU = 0.2
_CONFIRM_FRAMES = 2

app = FastAPI(title="object detection + tracking")


def _sweep_stale_results() -> None:
    """Drop annotated results the app never fetched, so /tmp does not grow unbounded."""
    try:
        now = time.time()
        for name in os.listdir(_RESULTS_DIR):
            fp = os.path.join(_RESULTS_DIR, name)
            if os.path.isfile(fp) and now - os.path.getmtime(fp) > _RESULT_TTL_S:
                os.unlink(fp)
    except OSError:
        # A failed sweep must not block tracking.
        pass


# The marketing name is often unset on ROCm; map the PCI device id to the model instead.
_GPU_PCI_NAMES = {
    "0x74a1": "AMD Instinct MI300X",
    "0x74a5": "AMD Instinct MI325X",
    "0x75a0": "AMD Instinct MI350X",
    "0x75a3": "AMD Instinct MI355X",
}


@lru_cache(maxsize=1)
def _gpu_name() -> str:
    name = ""
    try:
        n = torch.cuda.get_device_name(0) if torch.cuda.is_available() else ""
        if n and "gfx" not in n.lower():
            name = n
    except Exception:
        # Fall through to rocm-smi / rocminfo.
        pass
    if not name:
        try:
            out = subprocess.run(["rocm-smi", "--showproductname"], capture_output=True, text=True, timeout=10).stdout
            m = re.search(r"Card Model:\s*(0x[0-9a-fA-F]+)", out)
            if m and m.group(1).lower() in _GPU_PCI_NAMES:
                name = _GPU_PCI_NAMES[m.group(1).lower()]
        except Exception:
            # rocm-smi may be absent.
            pass
    if not name:
        try:
            out = subprocess.run(["rocminfo"], capture_output=True, text=True, timeout=10).stdout
            m = re.search(r"\bName:\s*(gfx\w+)", out)
            if m:
                name = f"AMD Instinct ({m.group(1)})"
        except Exception:
            # rocminfo may be absent.
            pass
    return name


_model: Optional[Tuple[AutoProcessor, OmDetTurboForObjectDetection]] = None
_labeler: Optional[Tuple[AutoProcessor, AutoModel]] = None
# The detector keeps a cache of encoded prompts that each forward pass updates, so calls
# into either model are serialised.
_model_lock = threading.RLock()


def _source(name: str) -> str:
    local = os.path.join(MODEL_DIR, name)
    return local if os.path.isdir(local) else name


def _get_model() -> Tuple[AutoProcessor, OmDetTurboForObjectDetection]:
    global _model, _labeler
    with _model_lock:
        if _model is None:
            src = _source(MODEL_NAME)
            processor = AutoProcessor.from_pretrained(src)
            model = OmDetTurboForObjectDetection.from_pretrained(src).to(DEVICE).eval()
            label_src = _source(LABEL_MODEL)
            _labeler = (
                AutoProcessor.from_pretrained(label_src),
                AutoModel.from_pretrained(label_src).to(DEVICE).eval(),
            )
            # The first pass for an input shape is slow while kernels are picked; take it here
            # rather than in the first request. Batches are padded to BATCH, so the shape
            # never changes afterwards.
            size = processor.image_processor.size
            blank = np.zeros((size["height"], size["width"], 3), dtype=np.uint8)
            _model = (processor, model)
            _infer([blank] * BATCH, ["object"])
        return _model


def _parse_classes(raw: str) -> List[str]:
    seen: Dict[str, None] = {}
    for part in raw.split(","):
        name = re.sub(r"\s+", " ", part).strip().lower()
        if name:
            seen.setdefault(name, None)
    return list(seen)


def _infer(images: List[np.ndarray], vocabulary: List[str]) -> List[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """Raw boxes, scores and vocabulary indices for each RGB image, down to LOW_CONF."""
    processor, model = _model
    real = len(images)
    images = images + [images[-1]] * (-real % BATCH)
    out = []
    with _model_lock, torch.inference_mode():
        for i in range(0, len(images), BATCH):
            batch = images[i : i + BATCH]
            inputs = processor(images=batch, text=[vocabulary] * len(batch), return_tensors="pt").to(DEVICE)
            results = processor.post_process_grounded_object_detection(
                model(**inputs),
                text_labels=[vocabulary] * len(batch),
                threshold=LOW_CONF,
                nms_threshold=NMS_IOU,
                target_sizes=[img.shape[:2] for img in batch],
            )
            for r in results:
                out.append(
                    (
                        r["boxes"].float().cpu().numpy().reshape(-1, 4),
                        r["scores"].float().cpu().numpy(),
                        r["labels"].cpu().numpy().astype(int),
                    )
                )
    return out[:real]


def _regions(w: int, h: int) -> List[Tuple[int, int, int, int]]:
    """The full frame, then the tiles TRACK_IMGSZ calls for, as (x0, y0, x1, y1)."""
    size = _model[0].image_processor.size
    n = max(1, round(IMGSZ / max(size["height"], size["width"])))
    regions = [(0, 0, w, h)]
    if n > 1:
        tw, th = min(w, math.ceil(w / n * (1 + _TILE_OVERLAP))), min(h, math.ceil(h / n * (1 + _TILE_OVERLAP)))
        for j in range(n):
            for i in range(n):
                x0, y0 = round(i * (w - tw) / (n - 1)), round(j * (h - th) / (n - 1))
                regions.append((x0, y0, x0 + tw, y0 + th))
    return regions


def _detect(frames: List[np.ndarray], vocabulary: List[str]) -> List[sv.Detections]:
    """One set of detections per RGB frame: one box per object, scene-sized boxes dropped."""
    h, w = frames[0].shape[:2]
    regions = _regions(w, h)
    raw = _infer([f[y0:y1, x0:x1] for f in frames for x0, y0, x1, y1 in regions], vocabulary)
    out = []
    for i in range(len(frames)):
        boxes, scores, labels = [], [], []
        for k, (x0, y0, x1, y1) in enumerate(regions):
            b, s, c = raw[i * len(regions) + k]
            if k:
                # Drop boxes cut off at an edge this tile shares with another one.
                cut = np.zeros(len(b), dtype=bool)
                if x0 > 0:
                    cut |= b[:, 0] <= _TILE_EDGE_PX
                if y0 > 0:
                    cut |= b[:, 1] <= _TILE_EDGE_PX
                if x1 < w:
                    cut |= b[:, 2] >= x1 - x0 - _TILE_EDGE_PX
                if y1 < h:
                    cut |= b[:, 3] >= y1 - y0 - _TILE_EDGE_PX
                b, s, c = b[~cut] + np.array([x0, y0, x0, y0], dtype=np.float32), s[~cut], c[~cut]
            boxes.append(b)
            scores.append(s)
            labels.append(c)
        b, s, c = np.concatenate(boxes), np.concatenate(scores), np.concatenate(labels)
        mx, my = _SCENE_MARGIN * w, _SCENE_MARGIN * h
        scene = (b[:, 0] <= mx) & (b[:, 1] <= my) & (b[:, 2] >= w - mx) & (b[:, 3] >= h - my)
        b, s, c = b[~scene], s[~scene], c[~scene]
        if len(b):
            keep = torchvision.ops.nms(torch.from_numpy(b), torch.from_numpy(s), NMS_IOU).numpy()
            b, s, c = b[keep], s[keep], c[keep]
        out.append(sv.Detections(xyxy=b.reshape(-1, 4), confidence=s, class_id=c))
    return out


def _frames(path: str) -> Iterator[np.ndarray]:
    cap = cv2.VideoCapture(path)
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                return
            yield frame
    finally:
        cap.release()


def _update(
    tracker: ByteTrackTracker, det: sv.Detections, votes: Dict[int, Counter]
) -> List[Tuple[int, int, List[float]]]:
    """Advance the tracker one frame: (track id, vocabulary index, box) per confirmed track."""
    tracked = tracker.update(det)
    rows: List[Tuple[int, int, List[float]]] = []
    if not len(tracked):
        return rows
    for xyxy, tid, cid in zip(tracked.xyxy, tracked.tracker_id, tracked.class_id):
        # Unconfirmed tracks and unmatched detections come back with id -1.
        if tid < 0:
            continue
        # The tracker numbers from zero; ids are reported from one.
        tid = int(tid) + 1
        votes[tid][int(cid)] += 1
        rows.append((tid, int(cid), [float(v) for v in xyxy]))
    return rows


def _settle_labels(
    src: str, per_frame: List[List[Tuple[int, int, List[float]]]], votes: Dict[int, Counter], vocabulary: List[str]
) -> Dict[int, str]:
    """Each track's name: the one it was detected as most often, unless another name contests it.

    Scores for related names sit close together, so the name of any single frame, the last
    one included, can be the wrong one. A contested track is settled by comparing crops of
    it with each contesting name.
    """
    labels = {tid: vocabulary[v.most_common(1)[0][0]] for tid, v in votes.items()}
    contested = {}
    for tid, v in votes.items():
        names = [c for c, n in v.items() if n >= _LABEL_SHARE * sum(v.values())]
        if len(names) > 1:
            contested[tid] = names
    if not contested:
        return labels

    seen: Dict[int, List[Tuple[int, List[float]]]] = defaultdict(list)
    for fi, rows in enumerate(per_frame):
        for tid, _, box in rows:
            if tid in contested:
                seen[tid].append((fi, box))
    wanted: Dict[int, List[Tuple[int, List[float]]]] = defaultdict(list)
    for tid, obs in seen.items():
        for k in sorted(set(np.linspace(0, len(obs) - 1, min(_LABEL_CROPS, len(obs))).round().astype(int))):
            wanted[obs[k][0]].append((tid, obs[k][1]))
    crops: List[np.ndarray] = []
    owners: List[int] = []
    last = max(wanted)
    for fi, frame in enumerate(_frames(src)):
        for tid, (x0, y0, x1, y1) in wanted.get(fi, []):
            crop = frame[max(0, int(y0)) : int(y1), max(0, int(x0)) : int(x1)]
            if crop.size:
                crops.append(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))
                owners.append(tid)
        if fi >= last:
            break

    processor, model = _labeler
    texts = [f"a photo of a {name}" for name in vocabulary]
    logits = []
    with _model_lock, torch.inference_mode():
        for i in range(0, len(crops), 64):
            inputs = processor(text=texts, images=crops[i : i + 64], return_tensors="pt", padding=True).to(DEVICE)
            logits.append(model(**inputs).logits_per_image.float().cpu())
    if not logits:
        return labels
    scores = torch.cat(logits)
    owner = torch.tensor(owners)
    for tid, names in contested.items():
        rows = scores[owner == tid][:, names]
        if len(rows):
            labels[tid] = vocabulary[names[int(rows.softmax(-1).mean(0).argmax())]]
    return labels


def _render(
    src: str,
    dst: str,
    fps: float,
    per_frame: List[List[Tuple[int, int, List[float]]]],
    labels: Dict[int, str],
    vocabulary: List[str],
) -> None:
    """Write the video again with each track's box and final label drawn on every frame."""
    writer = None
    try:
        for frame, rows in zip(_frames(src), per_frame):
            if writer is None:
                h, w = frame.shape[:2]
                writer = cv2.VideoWriter(dst, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
                thickness = sv.calculate_optimal_line_thickness((w, h))
                boxes = sv.BoxAnnotator(thickness=thickness)
                names = sv.LabelAnnotator(
                    text_scale=1.25 * sv.calculate_optimal_text_scale((w, h)), text_thickness=thickness
                )
            if rows:
                ids = [tid for tid, _, _ in rows]
                det = sv.Detections(
                    xyxy=np.array([box for _, _, box in rows], dtype=np.float32),
                    # Coloured by the track's label, so each kind of object keeps one colour.
                    class_id=np.array([vocabulary.index(labels[tid]) for tid in ids]),
                    tracker_id=np.array(ids),
                )
                frame = boxes.annotate(frame, det)
                frame = names.annotate(frame, det, labels=[f"{labels[tid]} #{tid}" for tid in ids])
            writer.write(frame)
    finally:
        if writer is not None:
            writer.release()


def _separation(a: Sequence[float], b: Sequence[float]) -> float:
    """Gap between two boxes as a fraction of the larger one; zero once they overlap.

    Dividing by box size keeps the threshold meaningful as things move toward or away from
    the camera, which a gap in pixels would not.
    """
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    size = max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1]) or 1.0
    return math.hypot(dx, dy) / size


def _contact_events(timeline: List[Tuple[float, Dict[int, Tuple[str, Sequence[float]]]]]) -> List[Dict]:
    """Spans where a pair of tracks stayed in contact long enough to be worth reporting."""
    runs: Dict[Tuple[int, int], Dict] = {}
    done: List[Dict] = []
    for t, boxes in timeline:
        ids = sorted(boxes)
        touching = {
            (a, b)
            for i, a in enumerate(ids)
            for b in ids[i + 1 :]
            if _separation(boxes[a][1], boxes[b][1]) <= CONTACT_GAP
        }
        for pair in touching:
            run = runs.get(pair)
            if run is None:
                runs[pair] = {"start": t, "end": t, "labels": [boxes[pair[0]][0], boxes[pair[1]][0]], "ids": list(pair)}
            else:
                run["end"] = t
        for pair in [p for p in runs if p not in touching and t - runs[p]["end"] > CONTACT_EXPIRE_S]:
            done.append(runs.pop(pair))
    done.extend(runs.values())

    kept = sorted((d for d in done if d["end"] - d["start"] >= CONTACT_HOLD_S), key=lambda d: d["start"])
    merged: List[Dict] = []
    for run in kept:
        if merged and run["start"] - merged[-1]["end"] <= CONTACT_MERGE_S:
            prev = merged[-1]
            prev["end"] = max(prev["end"], run["end"])
            prev["labels"] = sorted(set(prev["labels"]) | set(run["labels"]))
            prev["ids"] = sorted(set(prev["ids"]) | set(run["ids"]))
        else:
            merged.append({**run, "labels": sorted(set(run["labels"]))})
    return [
        {
            "kind": "contact",
            "start": round(e["start"], 2),
            "end": round(e["end"], 2),
            "labels": e["labels"],
            "track_ids": [int(i) for i in e["ids"]],
        }
        for e in merged[:CONTACT_MAX]
    ]


@app.get("/health")
def health() -> dict:
    _get_model()
    return {
        "status": "ok",
        "model": MODEL_NAME,
        "gpu": _gpu_name(),
        "device": DEVICE,
        "torch": torch.__version__,
        "torchvision": torchvision.__version__,
        "nms_on_cpu": NMS_ON_CPU,
        "classes": DEFAULT_VOCABULARY,
    }


@app.post("/track")
def track(video: UploadFile = File(...), classes: str = Form("")) -> dict:
    _get_model()

    _sweep_stale_results()
    work = tempfile.mkdtemp()
    try:
        src = os.path.join(work, "input.mp4")
        with open(src, "wb") as f:
            f.write(video.file.read())

        cap = cv2.VideoCapture(src)
        opened = cap.isOpened()
        fps = cap.get(cv2.CAP_PROP_FPS)
        cap.release()
        if not opened:
            raise HTTPException(status_code=400, detail="could not read the video")
        # A container without a usable frame rate reports zero or less.
        if not math.isfinite(fps) or fps <= 0:
            fps = 25.0

        vocabulary = _parse_classes(classes) or DEFAULT_VOCABULARY
        # Each request is a separate video. Reusing a tracker would carry the previous
        # request's track ids and motion state into it, so results would depend on what
        # happened to be tracked before.
        tracker = ByteTrackTracker(
            lost_track_buffer=_LOST_TRACK_FRAMES,
            frame_rate=fps,
            track_activation_threshold=CONF,
            minimum_consecutive_frames=_CONFIRM_FRAMES,
            minimum_iou_threshold=_MATCH_IOU,
            high_conf_det_threshold=CONF,
        )
        per_frame: List[List[Tuple[int, int, List[float]]]] = []
        votes: Dict[int, Counter] = defaultdict(Counter)
        batch: List[np.ndarray] = []
        for frame in _frames(src):
            batch.append(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            if len(batch) == BATCH:
                per_frame.extend(_update(tracker, det, votes) for det in _detect(batch, vocabulary))
                batch = []
        if batch:
            per_frame.extend(_update(tracker, det, votes) for det in _detect(batch, vocabulary))
        if not per_frame:
            raise HTTPException(status_code=400, detail="no frames could be read from the video")

        labels = _settle_labels(src, per_frame, votes, vocabulary)
        spans: Dict[int, List[float]] = {}
        timeline: List[Tuple[float, Dict[int, Tuple[str, Sequence[float]]]]] = []
        for fi, rows in enumerate(per_frame):
            t = fi / fps
            for tid, _, _ in rows:
                spans.setdefault(tid, [t, t])[1] = t
            timeline.append((t, {tid: (labels[tid], box) for tid, _, box in rows}))

        raw = os.path.join(work, "raw.mp4")
        _render(src, raw, fps, per_frame, labels, vocabulary)

        os.makedirs(_RESULTS_DIR, exist_ok=True)
        result_id = uuid.uuid4().hex
        out_path = os.path.join(_RESULTS_DIR, f"{result_id}.mp4")
        # Re-encode to H.264 so the annotated video plays in the browser, keeping the source's audio.
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                raw,
                "-i",
                src,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0?",
                # -shortest would cut the video whenever the audio track is the shorter one.
                "-t",
                f"{len(per_frame) / fps:.3f}",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                out_path,
            ],
            check=False,
        )
        out = [
            {"id": tid, "label": labels[tid], "start": round(t0, 1), "end": round(t1, 1)}
            for tid, (t0, t1) in sorted(spans.items())
        ]
        return {
            "tracks": out,
            "objects": sorted({t["label"] for t in out}),
            "vocabulary": vocabulary,
            "events": _contact_events(timeline),
            "result_id": result_id,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.get("/track/result/{result_id}")
def track_result(result_id: str) -> FileResponse:
    # Ids are generated tokens; reject any other shape and confine the path to the results dir.
    if not re.fullmatch(r"[0-9a-f]{32}", result_id):
        raise HTTPException(status_code=400, detail="invalid result id")
    base = os.path.realpath(_RESULTS_DIR)
    fp = os.path.realpath(os.path.join(base, f"{result_id}.mp4"))
    if not fp.startswith(base + os.sep) or not os.path.exists(fp):
        raise HTTPException(status_code=404, detail="result not found")

    def _cleanup() -> None:
        try:
            os.unlink(fp)
        except OSError:
            # The stale-result sweep will catch it.
            pass

    return FileResponse(fp, media_type="video/mp4", background=BackgroundTask(_cleanup))
