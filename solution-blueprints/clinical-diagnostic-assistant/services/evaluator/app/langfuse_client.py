# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Owns Langfuse client construction, credentials, and lifecycle. Callers use
the object `get_dataset()` returns to call its own `.run_experiment(...)`
method directly (see app/runner.py) -- the v4 SDK has no manual per-item
trace/link/score API for this file to wrap; `Dataset.run_experiment(...)`
is the way to produce a browsable Dataset Run in the Langfuse UI. In the
pinned langfuse==4.14.4 package (langfuse/_client/client.py,
langfuse/_client/datasets.py), `Langfuse.get_dataset(name)` returns a
`DatasetClient` exposing `.run_experiment(...)`.

IMPORTANT: never call `.shutdown()` here. `LangfuseResourceManager`
(langfuse/_client/resource_manager.py) is a process-wide singleton keyed by
public_key -- every `Langfuse(public_key=X)` construction in this process
shares the SAME background export threads, and `.shutdown()` permanently
stops and joins them without removing the singleton from its cache. Since
this class is constructed fresh on every run (webhook and CLI share this
code path), calling `.shutdown()` after the first run would permanently kill
data export for every run after it in the same process -- silently: the run
still "succeeds" locally, nothing raises, but nothing ever reaches the
Langfuse server again. `flush()` sends pending data without touching those
threads; the SDK's own `atexit.register(self.shutdown)`
(resource_manager.py:279) handles a clean shutdown when the process actually
exits, which we don't need to trigger ourselves.
"""
from __future__ import annotations

from typing import Any

from langfuse import Langfuse


class LangfuseRunClient:
    def __init__(self, public_key: str, secret_key: str, host: str) -> None:
        self._client = Langfuse(public_key=public_key, secret_key=secret_key, host=host)

    def get_dataset(self, dataset_name: str) -> Any:
        return self._client.get_dataset(dataset_name)

    def flush(self) -> None:
        """Sends any pending events now, without stopping the underlying
        SDK's shared background export threads -- see this module's
        docstring for why calling `.shutdown()` here would be a bug."""
        self._client.flush()
