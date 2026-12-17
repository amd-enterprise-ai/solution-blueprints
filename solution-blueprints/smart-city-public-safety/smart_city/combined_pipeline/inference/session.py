# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""MIGraphX inference sessions, with the compiled programs kept between starts.

Compiling a model for MIGraphX takes minutes and loading the compiled program takes
seconds. ONNX Runtime's MIGraphX provider saves a program to its model cache directory
and loads it from there when the file exists. Each program here has a directory of its
own under PIPELINE_COMPILE_CACHE_DIR, named after everything the program depends on, so a
program is only loaded by a configuration that would compile the same one. Without that
variable every session compiles.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from multiprocessing.synchronize import Lock
from pathlib import Path
from typing import Callable, Optional

import onnxruntime as ort
from combined_pipeline.control.gpu_identity import gpu_architecture
from combined_pipeline.orchestrator.gpu_router import check_session_providers

logger = logging.getLogger(__name__)

CACHE_DIR_ENV = "PIPELINE_COMPILE_CACHE_DIR"

_CACHE_DIR_OPTION = "migraphx_model_cache_dir"
_ROCM_VERSION_FILE = Path("/opt/rocm/.info/version")
# Written into a cache directory once its program has been compiled and has run. A
# directory without it holds a compile that was interrupted.
_COMPLETE_MARKER = "complete"

Validate = Callable[[ort.InferenceSession], None]


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _rocm_version() -> str:
    try:
        return _ROCM_VERSION_FILE.read_text().strip()
    except OSError:
        return ""


def cache_key(model_sha256: str, options: dict[str, str], architecture: str, environ: dict[str, str]) -> str:
    """Return the digest of everything a compiled program depends on.

    That is the model, the provider options other than the device index, the MIGraphX
    and HSA override variables, the ONNX Runtime and ROCm versions, and the GPU
    architecture the program is compiled for.
    """
    inputs = {
        "model": model_sha256,
        "options": {name: value for name, value in sorted(options.items()) if name != "device_id"},
        "environment": {
            name: value
            for name, value in sorted(environ.items())
            if name.startswith("MIGRAPHX_") or name == "HSA_OVERRIDE_GFX_VERSION"
        },
        "onnxruntime": ort.__version__,
        "rocm": _rocm_version(),
        "architecture": architecture,
    }
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:16]


def cache_entry(model_path: str, options: dict[str, str], device_index: int) -> Optional[Path]:
    """Return the cache directory for this model on this device, or None when caching is off.

    device_index is the GPU's index among those the container can use, before any
    per-process device mask.
    """
    root = os.environ.get(CACHE_DIR_ENV, "").strip()
    if not root:
        return None
    architecture = gpu_architecture(device_index) or "unknown"
    key = cache_key(_file_sha256(model_path), options, architecture, dict(os.environ))
    return Path(root) / f"{Path(model_path).stem}-{architecture}-{key}"


def has_program(entry: Optional[Path]) -> bool:
    """Whether the cache directory holds a complete compiled program."""
    return entry is not None and (entry / _COMPLETE_MARKER).is_file() and any(entry.glob("*.mxr"))


def _program_stamps(entry: Path) -> dict[str, int]:
    return {path.name: path.stat().st_mtime_ns for path in entry.glob("*.mxr")}


def _prepare(entry: Path) -> None:
    """Empty the cache directory, and delete the others of the same model and architecture.

    Those hold programs for options or versions that are no longer in use.
    """
    entry.parent.mkdir(parents=True, exist_ok=True)
    prefix = entry.name.rsplit("-", 1)[0] + "-"
    for sibling in entry.parent.iterdir():
        if sibling.is_dir() and sibling.name.startswith(prefix):
            shutil.rmtree(sibling)
    entry.mkdir()


def _build(model_path: str, options: dict[str, str], validate: Optional[Validate]) -> ort.InferenceSession:
    session = ort.InferenceSession(
        str(Path(model_path).resolve()),
        providers=[("MIGraphXExecutionProvider", options)],
    )
    check_session_providers(session.get_providers(), model_path)
    if validate is not None:
        validate(session)
    return session


def create_session(
    model_path: str,
    options: dict[str, str],
    compile_lock: Lock,
    entry: Optional[Path] = None,
    validate: Optional[Validate] = None,
) -> ort.InferenceSession:
    """Create a MIGraphX session for model_path, compiling the model unless entry holds its program.

    validate runs the session and raises if it does not work. A stored program that fails
    to load or to validate is deleted and the model is compiled again, and a compile that
    fails while the cache is in use is repeated without it. A damaged cache or a full
    volume therefore costs a compile and does not stop the pipeline.
    """
    if "MIGraphXExecutionProvider" not in ort.get_available_providers():
        raise RuntimeError(f"MIGraphXExecutionProvider unavailable: {ort.get_available_providers()}")
    name = Path(model_path).name

    # Compiling needs a lot of GPU memory, so sessions are created one at a time.
    with compile_lock:
        started = time.monotonic()
        if entry is not None and has_program(entry):
            stamps = _program_stamps(entry)
            try:
                session = _build(model_path, {**options, _CACHE_DIR_OPTION: str(entry)}, validate)
            except Exception:
                logger.warning("%s: the program cached in %s is unusable, compiling again", name, entry, exc_info=True)
            else:
                elapsed = time.monotonic() - started
                if _program_stamps(entry) == stamps:
                    logger.info("%s: loaded the compiled program from %s in %.0f s", name, entry, elapsed)
                else:
                    logger.warning(
                        "%s: MIGraphX did not accept the program in %s and compiled again in %.0f s",
                        name,
                        entry,
                        elapsed,
                    )
                return session

        build_options = options
        if entry is not None:
            try:
                _prepare(entry)
                build_options = {**options, _CACHE_DIR_OPTION: str(entry)}
            except OSError as exc:
                logger.warning(
                    "%s: cannot use the compile cache at %s (%s), compiling without it", name, entry.parent, exc
                )
                entry = None

        logger.info("%s: compiling for MIGraphX with options %s", name, options)
        started = time.monotonic()
        try:
            session = _build(model_path, build_options, validate)
        except Exception:
            if entry is None:
                raise
            # The provider saves the program as part of the build and fails the build when it
            # cannot, for example on a full volume. The cache must not stop the pipeline, so
            # the model is compiled once more without it. A model that cannot be compiled or
            # does not validate fails again there.
            logger.warning(
                "%s: the build with the cache at %s failed, compiling without it", name, entry, exc_info=True
            )
            shutil.rmtree(entry, ignore_errors=True)
            entry = None
            started = time.monotonic()
            session = _build(model_path, options, validate)
        elapsed = time.monotonic() - started
        if entry is None:
            logger.info("%s: compiled in %.0f s", name, elapsed)
            return session
        try:
            if not any(entry.glob("*.mxr")):
                raise OSError("the MIGraphX provider saved no program there")
            (entry / _COMPLETE_MARKER).touch()
            logger.info("%s: compiled in %.0f s and cached in %s", name, elapsed, entry)
        except OSError as exc:
            logger.warning(
                "%s: compiled in %.0f s, but the program was not cached in %s: %s", name, elapsed, entry, exc
            )
        return session
