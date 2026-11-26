# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import base64
import os
import re
import time
import warnings
from pathlib import Path

import cv2
import matplotlib.pyplot as plt
import numpy as np
import requests
from openai import OpenAI
from scipy import ndimage

warnings.filterwarnings("ignore")

# The vision encoder in the bundled AIMs takes 896x896, so anything larger is sent for
# nothing. Downscaling here also keeps the data URI small enough to echo back on chat.
MODEL_IMAGE_MAX_DIM = 896

# Anomalies are pixels this many standard deviations above the mean *of the tissue*.
ANOMALY_SIGMA = 2.5
# Smaller clusters than this are noise speckle, not findings worth boxing.
MIN_REGION_AREA = 20

client: OpenAI | None = None
model_name: str = ""


def readiness_check():
    """Check if the OpenAI-compatible endpoint is available."""
    try:
        models_url = os.environ["LLM_API_BASE_URL"] + "/models"
        api_key = os.environ.get("LLM_API_KEY")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        r = requests.get(models_url, headers=headers, timeout=2)
        if r.status_code == 200:
            return (r.json()["data"][0]["id"], 200)
        return (r.reason, r.status_code)
    except requests.exceptions.RequestException:
        return ("Error", 0)


def init_llm():
    """Point an OpenAI-compatible client at the AIM named by LLM_API_BASE_URL."""
    global client, model_name

    output, status_code = readiness_check()
    if status_code != 200:
        raise RuntimeError("Couldn't initialize LLM - the AIM service may not be ready.")

    model_name = os.environ.get("LLM_MODEL") or output
    client = OpenAI(
        base_url=os.environ["LLM_API_BASE_URL"],
        api_key=os.environ.get("LLM_API_KEY") or "no-key-required",
    )


def _complete(content: list[dict] | str, max_tokens: int = 2048) -> str:
    """Send one chat completion. `content` may carry text and image_url blocks."""
    if client is None:
        init_llm()
    assert client is not None

    response = client.chat.completions.create(
        model=model_name,
        temperature=0.1,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": content}],
    )
    return (response.choices[0].message.content or "").strip()


def encode_scan_for_model(image: np.ndarray | None) -> str | None:
    """Downscale and JPEG-encode a scan as a data URI the model can read."""
    if image is None:
        return None

    height, width = image.shape[:2]
    scale = min(1.0, MODEL_IMAGE_MAX_DIM / max(height, width))
    if scale < 1.0:
        image = cv2.resize(image, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_AREA)

    ok, buffer = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    if not ok:
        return None
    return "data:image/jpeg;base64," + base64.b64encode(buffer.tobytes()).decode("ascii")


MEDICAL_ANALYSIS_PROMPT = """
You are a radiologist AI assistant. The MRI scan is attached as an image. Look at it and
describe what you actually see, then reconcile that with the measurements below.

Use Markdown formatting with clear section headings.

Image Type (user-provided context, may be incorrect): {image_type}
Technical Parameters: {technical_params}
Patient Information: {patient_info}

Quantitative Findings:
{findings}

Measurements:
{measurements}

Please provide:
1. **Clinical Impression**: Overall assessment
2. **Detailed Findings**: What is visible in the image, and *where* in the image it is
   (describe location anatomically and by position, e.g. "upper-left quadrant")
3. **Quantitative Analysis**: Interpretation of measurements/statistics
4. **Recommendations**: Follow-up / additional imaging suggestions
5. **Technical Quality**: Image quality and acquisition notes

Where the automated measurements disagree with what you see, say so.

Important: This is for educational/research purposes. All clinical decisions must be made by qualified medical professionals.
"""


def _with_scan(text: str, scan_data_uri: str | None) -> list[dict] | str:
    """Attach the scan to a prompt, or send it as plain text if there is no image."""
    if not scan_data_uri:
        return text
    return [
        {"type": "text", "text": text},
        {"type": "image_url", "image_url": {"url": scan_data_uri}},
    ]


def _describe_regions(anomaly_stats: dict) -> str:
    """Spell out why the count is zero, so it cannot be read as a clean scan."""
    count = anomaly_stats.get("num_anomalous_regions", 0)
    bright = anomaly_stats.get("num_hyperintense_regions", 0)
    dark = anomaly_stats.get("num_hypointense_regions", 0)

    # An unreachable threshold means the scan was never searched in that direction.
    unreached = [
        name
        for name, key in (
            ("hyperintense", "hyperintense_threshold_reachable"),
            ("hypointense", "hypointense_threshold_reachable"),
        )
        if not anomaly_stats.get(key, True)
    ]
    note = f" — no pixel was within reach of the {' or '.join(unreached)} threshold" if unreached else ""

    if count:
        return f"{count} ({bright} hyperintense, {dark} hypointense){note}"
    if note:
        return f"0{note} (not a clinical finding)"
    return "0 — none beyond the thresholds and larger than the minimum region size"


def _stats_to_lines(data: dict | None) -> str:
    """Render a stats dict as readable lines, rather than a Python dict repr."""
    if not data:
        return "  (none)"
    lines = []
    for key, value in data.items():
        if isinstance(value, dict):
            inner = ", ".join(f"{k}={v}" for k, v in value.items())
            lines.append(f"  {key}: {inner}")
        else:
            lines.append(f"  {key}: {value}")
    return "\n".join(lines)


def _dict_to_kv_table(data: dict | None) -> list[list[str]]:
    if not data:
        return []
    rows: list[list[str]] = []
    for key, value in data.items():
        rows.append([str(key), str(value)])
    return rows


def _tissue_stats_to_table(tissue_stats: dict | None) -> list[list[str]]:
    if not tissue_stats:
        return []
    rows: list[list[str]] = []
    for cluster_name, stats in tissue_stats.items():
        pixel_count = ""
        percentage = ""
        if isinstance(stats, dict):
            pixel_count = str(stats.get("pixel_count", ""))
            percentage = str(stats.get("percentage", ""))
        rows.append([str(cluster_name), pixel_count, percentage])
    return rows


class MRIProcessor:
    def __init__(self):
        pass

    @staticmethod
    def _normalize_to_uint8(image: np.ndarray | None) -> np.ndarray | None:
        if image is None:
            return None

        arr = np.asarray(image, dtype=np.float32)
        arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)

        vmin = float(np.min(arr))
        vmax = float(np.max(arr))
        if not np.isfinite(vmin) or not np.isfinite(vmax) or vmax <= vmin:
            return np.zeros(arr.shape, dtype=np.uint8)

        scaled = (arr - vmin) / (vmax - vmin)
        scaled = np.clip(scaled, 0.0, 1.0)
        return (scaled * 255.0).astype(np.uint8)

    def load_dicom(self, dicom_path):
        """Load DICOM file."""
        try:
            import pydicom

            ds = pydicom.dcmread(dicom_path)
            image_data = ds.pixel_array.astype(np.float32)

            # Handle multi-frame DICOM by selecting a representative slice/frame
            if image_data.ndim == 3:
                mid = image_data.shape[0] // 2
                image_data = image_data[mid]
            elif image_data.ndim == 4:
                mid = image_data.shape[0] // 2
                image_data = image_data[mid, :, :, 0]

            image = self._normalize_to_uint8(image_data)

            metadata = {
                "patient_id": getattr(ds, "PatientID", "Unknown"),
                "study_date": getattr(ds, "StudyDate", "Unknown"),
                "modality": getattr(ds, "Modality", "Unknown"),
                "body_part": getattr(ds, "BodyPartExamined", "Unknown"),
                "slice_thickness": getattr(ds, "SliceThickness", "Unknown"),
                "pixel_spacing": getattr(ds, "PixelSpacing", "Unknown"),
            }

            return image, metadata
        except Exception as e:
            print(f"Error loading DICOM: {e}")
            return None, None

    def load_nifti(self, nifti_path):
        """Load NIfTI file."""
        try:
            import nibabel as nib

            img = nib.load(nifti_path)
            image_data = img.get_fdata(dtype=np.float32)
            original_shape = tuple(image_data.shape)

            slice_index = None
            time_index = None

            if image_data.ndim == 4:
                time_index = 0
                image_data = image_data[:, :, :, time_index]

            if image_data.ndim == 3:
                slice_index = image_data.shape[2] // 2
                image_data = image_data[:, :, slice_index]

            if image_data.ndim != 2:
                raise ValueError(f"Unsupported NIfTI image dimensionality: {image_data.ndim}D")

            image = self._normalize_to_uint8(image_data)

            metadata = {
                "shape": original_shape,
                "view_shape": tuple(image_data.shape),
                "affine": img.affine.tolist(),
                "header": str(img.header)[:200] + "...",
                "selected_slice_index": slice_index,
                "selected_time_index": time_index,
            }

            return image, metadata
        except Exception as e:
            print(f"Error loading NIfTI: {e}")
            return None, None

    def preprocess_image(self, image):
        """Preprocess MRI image."""
        if image is None:
            return None

        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(image)
        filtered = cv2.GaussianBlur(enhanced, (3, 3), 0)
        return filtered

    def segment_brain_tissue(self, image):
        """Segment tissue using K-means clustering."""
        if image is None:
            return None, {}

        from sklearn.cluster import KMeans

        pixels = image.reshape((-1, 1))
        kmeans = KMeans(n_clusters=4, random_state=42, n_init=10)
        labels = kmeans.fit_predict(pixels)
        segmented = labels.reshape(image.shape)

        unique, counts = np.unique(labels, return_counts=True)
        total_pixels = len(pixels)

        tissue_stats = {}
        for cluster, count in zip(unique, counts):
            percentage = (count / total_pixels) * 100
            tissue_stats[f"Tissue_Cluster_{cluster}"] = {"pixel_count": int(count), "percentage": round(percentage, 2)}

        return segmented, tissue_stats

    @staticmethod
    def _tissue_mask(image):
        """Foreground, whether the background is dark (scanner) or light (screenshot).

        Split with Otsu and keep the textured side: anatomy has structure, background is
        flat. Holes are filled because a bright lesion inside darker anatomy falls on the
        *background* side of the split, which would exclude it from the search entirely.
        """
        threshold, _ = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        above, below = image > threshold, image <= threshold
        if above.sum() < 64 or below.sum() < 64:
            return np.ones(image.shape, dtype=bool)

        mask = above if image[above].std() >= image[below].std() else below
        mask = ndimage.binary_fill_holes(mask)

        # Covering nearly all or nearly none of the frame means it separated nothing.
        coverage = float(mask.mean())
        if coverage < 0.02 or coverage > 0.98:
            return np.ones(image.shape, dtype=bool)
        return mask

    @staticmethod
    def _clean_regions(flagged):
        """Open away single-pixel speckle, then drop anything under MIN_REGION_AREA."""
        opened = ndimage.binary_opening(flagged, np.ones((3, 3)))
        labels, count = ndimage.label(opened)
        if not count:
            return opened
        sizes = ndimage.sum(opened, labels, range(1, count + 1))
        keep = [i + 1 for i, size in enumerate(sizes) if size >= MIN_REGION_AREA]
        return np.isin(labels, keep)

    def detect_anomalies(self, image):
        """Find unusually bright *or* unusually dark regions within the tissue.

        Returns (mask, boxes, stats); each box carries a "kind" of "hyperintense" or
        "hypointense". Searching both directions matters because a hypointense lesion is
        invisible to a one-sided test: on a phantom with a known dark lesion the upward
        threshold alone finds nothing at all.

        Statistics come from tissue pixels only — measuring the whole frame lets a bright
        background inflate the mean and standard deviation until the threshold leaves the
        0-255 range, at which point nothing can ever be detected and the result silently
        reads as "no anomalies".
        """
        if image is None:
            return None, [], {}

        values = image.astype(np.float32)
        mask = self._tissue_mask(image)
        tissue = values[mask]

        mean_intensity = float(tissue.mean())
        std_intensity = float(tissue.std())
        high = mean_intensity + ANOMALY_SIGMA * std_intensity
        low = mean_intensity - ANOMALY_SIGMA * std_intensity

        stats = {
            "mean_intensity": round(mean_intensity, 2),
            "std_intensity": round(std_intensity, 2),
            "hyperintense_threshold": round(high, 2),
            "hypointense_threshold": round(low, 2),
            "num_anomalous_regions": 0,
            "num_hyperintense_regions": 0,
            "num_hypointense_regions": 0,
            "anomalous_pixel_percentage_of_tissue": 0.0,
            "detector_status": "ok",
        }

        # Reported per direction. The tissue mask removes the dark background, so the
        # value distribution is truncated from below while keeping a long bright tail
        # (skull, fat); that inflates the standard deviation until the low threshold can
        # fall beneath the darkest surviving pixel. A zero from an unreachable threshold
        # means "could not look", not "nothing there", and must not read as a clean scan.
        stats["hyperintense_threshold_reachable"] = high <= float(tissue.max())
        stats["hypointense_threshold_reachable"] = low >= float(tissue.min())

        if not stats["hyperintense_threshold_reachable"] and not stats["hypointense_threshold_reachable"]:
            stats["detector_status"] = "no_pixels_beyond_threshold"
            return np.zeros(image.shape, dtype=bool), [], stats

        boxes: list[dict] = []
        found = np.zeros(image.shape, dtype=bool)
        for kind, flagged in (
            ("hyperintense", values > high),
            ("hypointense", values < low),
        ):
            regions = self._clean_regions(flagged & mask)
            labels, _ = ndimage.label(regions)
            boxes.extend(
                {
                    "x": int(c.start),
                    "y": int(r.start),
                    "w": int(c.stop - c.start),
                    "h": int(r.stop - r.start),
                    "kind": kind,
                }
                for r, c in ndimage.find_objects(labels)
            )
            found |= regions
            stats[f"num_{kind}_regions"] = int(labels.max())

        stats["num_anomalous_regions"] = len(boxes)
        # Relative to the tissue searched, not the whole frame — the mean and standard
        # deviation above are tissue-only, and mixing denominators in one table misleads.
        stats["anomalous_pixel_percentage_of_tissue"] = round(float(found.sum()) / float(mask.sum()) * 100.0, 4)

        return found, boxes, stats

    def calculate_measurements(self, image, pixel_spacing=None):
        """Calculate various measurements from the MRI."""
        if image is None:
            return {}

        measurements = {
            "image_dimensions": f"{image.shape[0]} x {image.shape[1]} pixels",
            "total_pixels": int(image.size),
            "mean_intensity": round(float(np.mean(image)), 2),
            "max_intensity": int(np.max(image)),
            "min_intensity": int(np.min(image)),
            "intensity_std": round(float(np.std(image)), 2),
            "signal_to_noise_ratio": round(float(np.mean(image)) / (float(np.std(image)) + 1e-8), 2),
        }

        if pixel_spacing and pixel_spacing != "Unknown":
            try:
                spacing = float(pixel_spacing[0]) if isinstance(pixel_spacing, list) else float(pixel_spacing)
                measurements["pixel_spacing_mm"] = spacing
                measurements["physical_width_mm"] = round(image.shape[1] * spacing, 2)
                measurements["physical_height_mm"] = round(image.shape[0] * spacing, 2)
            except (ValueError, TypeError):
                warnings.warn(
                    f"Failed to interpret pixel_spacing '{pixel_spacing}' as float; "
                    "physical size measurements will be omitted."
                )

        return measurements

    def generate_visualization(self, original, preprocessed, segmented, anomalies):
        """Generate a 2x2 visualization panel."""
        fig, axes = plt.subplots(2, 2, figsize=(15, 12))

        axes[0, 0].imshow(original, cmap="gray")
        axes[0, 0].set_title("Original MRI", fontsize=14, fontweight="bold")
        axes[0, 0].axis("off")

        axes[0, 1].imshow(preprocessed, cmap="gray")
        axes[0, 1].set_title("Enhanced (CLAHE + Gaussian Filter)", fontsize=14, fontweight="bold")
        axes[0, 1].axis("off")

        axes[1, 0].imshow(segmented, cmap="viridis")
        axes[1, 0].set_title("Tissue Segmentation (K-means)", fontsize=14, fontweight="bold")
        axes[1, 0].axis("off")

        # Always render a meaningful view: show the preprocessed image, and overlay anomalies.
        axes[1, 1].imshow(preprocessed, cmap="gray")
        if anomalies is not None and np.any(anomalies):
            overlay = np.zeros_like(preprocessed, dtype=np.uint8)
            overlay[anomalies] = 255
            axes[1, 1].imshow(overlay, cmap="Reds", alpha=0.35)
            subtitle = "(overlay)"
        else:
            subtitle = "(none detected)"
        axes[1, 1].set_title(f"Anomaly Detection {subtitle}", fontsize=14, fontweight="bold")
        axes[1, 1].axis("off")

        plt.tight_layout()
        return fig


def process_mri_scan(file_path, patient_info="Not provided", image_type="MRI Brain"):
    """Process an MRI scan and stream progress updates."""
    if file_path is None:
        yield None, "Please upload an MRI file", [], "", [], [], None, None
        return

    processor = MRIProcessor()
    start_time = time.time()

    try:
        yield None, "Loading image...", [], "", [], [], None, None
        file_path_str = str(file_path)

        file_path_lower = file_path_str.lower()
        if file_path_lower.endswith(".nii.gz"):
            file_extension = ".nii.gz"
        else:
            file_extension = Path(file_path_lower).suffix

        if file_extension == ".dcm":
            image, metadata = processor.load_dicom(file_path_str)
            pixel_spacing = metadata.get("pixel_spacing", None) if metadata else None
        elif file_extension in [".nii", ".nii.gz"]:
            image, metadata = processor.load_nifti(file_path_str)
            pixel_spacing = None
        else:
            image = cv2.imread(file_path_str, cv2.IMREAD_GRAYSCALE)
            metadata = {"file_type": "standard_image"}
            pixel_spacing = None

            if image is None:
                nifti_image, nifti_metadata = processor.load_nifti(file_path_str)
                if nifti_image is not None:
                    image, metadata = nifti_image, nifti_metadata
                    file_extension = ".nii.gz" if file_path_lower.endswith(".nii.gz") else ".nii"

        if image is None:
            yield None, "Error: Could not load the image file", [], "", [], [], None, None
            return

        yield None, "Preprocessing image...", [], "", [], [], None, None
        preprocessed = processor.preprocess_image(image)

        yield None, "Segmenting tissue...", [], "", [], [], None, None
        segmented, tissue_stats = processor.segment_brain_tissue(preprocessed)

        yield None, "Detecting anomalies...", [], "", [], [], None, None
        anomalies, anomaly_boxes, anomaly_stats = processor.detect_anomalies(preprocessed)

        yield None, "Calculating measurements...", [], "", [], [], None, None
        measurements = processor.calculate_measurements(image, pixel_spacing)

        yield None, "Generating visualization...", [], "", [], [], None, None
        viz_fig = processor.generate_visualization(image, preprocessed, segmented, anomalies)

        findings_text = "\n\n".join(
            [
                "Tissue Segmentation Analysis:\n" + _stats_to_lines(tissue_stats),
                "Anomaly Detection Results:\n" + _stats_to_lines(anomaly_stats),
                "Image Metadata:\n" + _stats_to_lines(metadata),
            ]
        )
        measurements_text = "Image Measurements:\n" + _stats_to_lines(measurements)
        technical_params = f"File type: {file_extension}, Processing time: {time.time() - start_time:.2f}s"

        scan_data_uri = encode_scan_for_model(preprocessed)
        scan_height, scan_width = preprocessed.shape[:2]
        findings = {"boxes": anomaly_boxes, "width": int(scan_width), "height": int(scan_height)}

        yield viz_fig, "Generating AI report...", [], "", [], [], None, None

        prompt = MEDICAL_ANALYSIS_PROMPT.format(
            image_type=image_type,
            findings=findings_text,
            measurements=measurements_text,
            patient_info=patient_info,
            technical_params=technical_params,
        )
        ai_analysis = _complete(_with_scan(prompt, scan_data_uri))

        summary_stats = {
            "Processing Time": f"{time.time() - start_time:.2f} seconds",
            "Image Dimensions": measurements.get("image_dimensions", "Unknown"),
            "Number of Tissue Clusters": str(len(tissue_stats)),
            "Anomalous Regions Detected": _describe_regions(anomaly_stats),
            "Signal-to-Noise Ratio": str(measurements.get("signal_to_noise_ratio", "N/A")),
            "Mean Intensity": str(measurements.get("mean_intensity", "N/A")),
        }

        yield (
            viz_fig,
            "✅ MRI Analysis Completed Successfully",
            _dict_to_kv_table(summary_stats),
            ai_analysis,
            _tissue_stats_to_table(tissue_stats),
            _dict_to_kv_table(anomaly_stats),
            scan_data_uri,
            findings,
        )
        return

    except Exception as e:
        yield None, f"❌ Error processing MRI: {str(e)}", [], "", [], [], None, None
        return


# Matches a line whose entire point is a disclaimer, e.g. "Not medical advice." or
# "*This is not a substitute for professional medical advice.*"
_DISCLAIMER_LINE = re.compile(
    r"\bnot\s+(?:a\s+substitute\s+for\s+)?(?:medical|clinical)\s+advice\b"
    r"|\bnot\s+a\s+(?:clinical\s+)?(?:diagnosis|substitute)\b"
    r"|\bconsult\s+(?:a|your)\s+(?:qualified\s+)?(?:physician|doctor|healthcare)\b",
    re.IGNORECASE,
)

# Two, because models often emit a blank line and then the disclaimer, or split it in two.
_MAX_DISCLAIMER_LINES = 2

# Long enough for a one-sentence sign-off, short enough to never be a real answer.
_MAX_DISCLAIMER_CHARS = 160


def _strip_trailing_disclaimer(reply: str) -> str:
    """Drop a trailing "Not medical advice." sign-off from a chat reply.

    The prompt asks the model not to add one, but models append disclaimers to medical
    answers regardless, and ChatPanel already shows one permanently above the thread —
    so it read twice. Only trailing lines are considered, only short ones, and never
    the whole reply: a direct question about medical advice still gets its answer.
    """
    lines = reply.rstrip().split("\n")
    removed = 0
    while lines and removed < _MAX_DISCLAIMER_LINES:
        candidate = lines[-1].strip().strip("*_>#- ").strip()
        if not candidate:
            lines.pop()
            continue
        if len(candidate) > _MAX_DISCLAIMER_CHARS or not _DISCLAIMER_LINE.search(candidate):
            break
        # Never strip the reply down to nothing.
        if not any(line.strip() for line in lines[:-1]):
            break
        lines.pop()
        removed += 1
    return "\n".join(lines).rstrip()


def doctor_chat_with_history(
    history: list[dict[str, str]] | None,
    report_markdown: str,
    user_message: str,
    *,
    scan_data_uri: str | None = None,
    max_history_messages: int = 10,
) -> str:
    """Chat-style Q&A over the report, with the scan attached when one is available.

    The prompt is designed to:
    - Avoid re-stating the full report on every follow-up.
    - Avoid claims of being a medical professional.
    - Always include a clear non-medical-advice disclaimer.
    """

    def _content_to_text(value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, str):
            return value
        if isinstance(value, (int, float, bool)):
            return str(value)
        if isinstance(value, dict):
            # Common shapes from chat UIs / multimodal payloads.
            for key in ("text", "value", "content"):
                inner = value.get(key)
                if isinstance(inner, str) and inner.strip():
                    return inner
            return str(value)
        if isinstance(value, (list, tuple)):
            parts: list[str] = []
            for item in value:
                text = _content_to_text(item)
                if text.strip():
                    parts.append(text)
            return "\n".join(parts)
        return str(value)

    trimmed_history = []
    if history:
        # Keep only the most recent messages to avoid huge prompts.
        trimmed_history = history[-max_history_messages:]

    history_text_lines: list[str] = []
    for msg in trimmed_history:
        role = (msg.get("role") or "").strip().lower()
        content = _content_to_text(msg.get("content")).strip()
        if not content:
            continue
        if role not in {"user", "assistant"}:
            role = "assistant" if role else "assistant"
        history_text_lines.append(f"{role.upper()}: {content}")
    history_text = "\n".join(history_text_lines).strip()

    prompt = (
        "You are an AI assistant for an MRI analysis demo. You are NOT a clinician and you must NOT claim to be a medical professional. "
        "Do not imply you are providing medical advice.\n\n"
        "Goal: answer the user's question conversationally and concisely, using the report as context. "
        "Do NOT repeat the full report unless the user explicitly asks for a full reprint. "
        "If the user asks follow-up questions, assume the report has already been discussed and respond appropriately.\n\n"
        + ("The scan itself is attached; you may refer to what you see in it.\n\n" if scan_data_uri else "")
        + "Style requirements:\n"
        "- Use Markdown.\n"
        "- Prefer 3-8 sentences unless the user asks for more detail.\n"
        "- If uncertain, say what you can infer from the report and what can't be determined.\n"
        "- Do not append a disclaimer; the interface shows one permanently above the chat.\n\n"
        "MRI REPORT (context):\n"
        f"{report_markdown.strip()}\n\n"
        "CONVERSATION SO FAR:\n"
        f"{history_text if history_text else '(no prior messages)'}\n\n"
        "USER QUESTION:\n"
        f"{user_message.strip()}\n"
    )
    return _strip_trailing_disclaimer(_complete(_with_scan(prompt, scan_data_uri)))
