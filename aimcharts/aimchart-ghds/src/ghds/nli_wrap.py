# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
import logging
import math
import os
from typing import Mapping, Optional

log = logging.getLogger("ghds")

# The NLI pairs are short, so more threads than this only add overhead.
MAX_AUTO_THREADS = 8


def _read_text(path: str) -> Optional[str]:
    """The stripped contents of a file, or None when the file does not exist or cannot be read."""
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None  # not running under that cgroup version, or not in a container


def _read_cpu_limit() -> Optional[str]:
    """The container's CPU limit as "<quota> <period>" (cgroup v2 cpu.max format), or None when unknown."""
    limit = _read_text("/sys/fs/cgroup/cpu.max")
    if limit is not None:
        return limit
    quota = _read_text("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")
    period = _read_text("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
    if quota is None or period is None:
        return None
    return "max 100000" if quota == "-1" else f"{quota} {period}"


def _quota_cpus(limit: Optional[str]) -> Optional[int]:
    """The CPUs a "<quota> <period>" limit allows, rounded up; None when there is no limit or it is malformed."""
    parts = (limit or "").split()
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit() or int(parts[1]) == 0:
        return None
    return math.ceil(int(parts[0]) / int(parts[1]))


def nli_threads(
    environ: Optional[Mapping[str, str]] = None,
    cpu_limit: Optional[str] = None,
    affinity: Optional[int] = None,
) -> int:
    """How many threads the NLI model should use.

    torch starts one thread per CPU of the host by default. In a container limited to a few CPUs on a large
    host that is far too many and slows every NLI pair down, so use the container's CPU limit instead (or
    the CPUs the process may run on), capped at MAX_AUTO_THREADS. NLI_THREADS overrides the choice.
    """
    environ = os.environ if environ is None else environ
    raw = environ.get("NLI_THREADS", "")
    if raw.isdigit() and int(raw) >= 1:
        return int(raw)
    cpus = len(os.sched_getaffinity(0)) if affinity is None else affinity
    quota_cpus = _quota_cpus(_read_cpu_limit() if cpu_limit is None else cpu_limit)
    if quota_cpus is not None:
        cpus = min(cpus, quota_cpus)
    return max(1, min(cpus, MAX_AUTO_THREADS))


def make_predict(path, id2label, max_len=512):
    # Imported here so that importing the API does not load torch and transformers.
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    threads = nli_threads()
    torch.set_num_threads(threads)
    log.info("NLI model uses %d threads", threads)
    tok = AutoTokenizer.from_pretrained(path)
    mdl = AutoModelForSequenceClassification.from_pretrained(path)
    mdl.eval()
    id2label = {int(k): v for k, v in id2label.items()}

    def predict(premise, hypothesis):
        enc = tok(premise, hypothesis, truncation="only_first", max_length=max_len, return_tensors="pt")
        with torch.no_grad():
            p = torch.softmax(mdl(**enc).logits, -1)[0].tolist()
        return {id2label[i]: p[i] for i in range(len(p))}

    return predict
