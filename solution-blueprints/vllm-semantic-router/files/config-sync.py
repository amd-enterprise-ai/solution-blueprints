# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Mirror the router ConfigMap into a shared directory and keep the dashboard in step with it.

The router watches the mirrored config.yaml and reloads itself when it changes. The dashboard
mounts the ConfigMap with a subPath, which Kubernetes never refreshes, and refuses to save while
that file differs from the ConfigMap. DASHBOARD_MODE decides how the dashboard is kept in step:

- restart: restart the dashboard Deployment after a change, so it mounts the ConfigMap afresh.
- mount: once, patch the dashboard Deployment to read the mirrored file as well, so it never
  goes stale and needs no restart. The patch is re-applied if a deploy reverts it.
With no dashboard (DASHBOARD_DEPLOYMENT empty), only the router's files are synced.
"""

import json
import logging
import os
import ssl
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, Dict, Optional

API = "https://kubernetes.default.svc"
SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
NAMESPACE = os.environ["NAMESPACE"]
CONFIGMAP = os.environ["CONFIGMAP_NAME"]
TARGET_DIR = Path(os.environ["TARGET_DIR"])
MODE = os.environ.get("DASHBOARD_MODE", "restart")
DASHBOARD = os.environ.get("DASHBOARD_DEPLOYMENT", "")
RESTART_DELAY = float(os.environ.get("RESTART_DELAY_SECONDS", "5"))
RECONCILE_INTERVAL = float(os.environ.get("RECONCILE_INTERVAL_SECONDS", "20"))
MAIN_KEY = "config.yaml"

# Mode "mount" only.
LIVE_VOLUME = "config-live"
LIVE_MOUNT_PATH = os.environ.get("DASHBOARD_LIVE_MOUNT_PATH", "/app/config-live")

LIST_PATH = f"/api/v1/namespaces/{NAMESPACE}/configmaps"
DASHBOARD_PATH = f"/apis/apps/v1/namespaces/{NAMESPACE}/deployments/{DASHBOARD}"
CTX = ssl.create_default_context(cafile=str(SA_DIR / "ca.crt"))
LOG = logging.getLogger("config-sync")
_restart_timer: Optional[threading.Timer] = None


def request(
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
    content_type: str = "application/json",
    timeout: int = 30,
) -> IO[bytes]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method)
    # Read the token on every call: projected tokens rotate.
    req.add_header("Authorization", "Bearer " + (SA_DIR / "token").read_text().strip())
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", content_type)
    return urllib.request.urlopen(req, context=CTX, timeout=timeout)  # type: ignore[no-any-return]


def sync_files(data: Dict[str, str]) -> str:
    """Write every key atomically and drop files whose key is gone. Returns "created", "changed" or "unchanged"."""
    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    state = "unchanged"
    # config.yaml last, so the router never sees it before the files it refers to.
    for key in sorted(data, key=lambda k: k == MAIN_KEY):
        if "/" in key or key.startswith("."):
            continue
        content = data[key].encode()
        target = TARGET_DIR / key
        if target.exists():
            if target.read_bytes() == content:
                continue
            state = "changed"
        elif state == "unchanged":
            state = "created"
        tmp = TARGET_DIR / f".{key}.tmp"
        with open(tmp, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    # Remove files whose key left the ConfigMap, after config.yaml no longer refers to them.
    for path in TARGET_DIR.iterdir():
        if path.is_file() and not path.name.startswith(".") and path.name not in data:
            path.unlink()
            state = "changed"
    return state


def restart_dashboard() -> None:
    stamp = datetime.now(timezone.utc).isoformat()
    patch = {"spec": {"template": {"metadata": {"annotations": {"kubectl.kubernetes.io/restartedAt": stamp}}}}}
    try:
        with request("PATCH", DASHBOARD_PATH, patch, "application/strategic-merge-patch+json"):
            LOG.info("restarted dashboard %s", DASHBOARD)
    except Exception:  # noqa: BLE001 - a failed restart must not stop the watcher
        LOG.exception("could not restart dashboard %s", DASHBOARD)


def schedule_restart() -> None:
    """Restart the dashboard once, RESTART_DELAY seconds after the last change."""
    global _restart_timer
    if MODE != "restart" or not DASHBOARD:
        return
    if _restart_timer is not None:
        _restart_timer.cancel()
    _restart_timer = threading.Timer(RESTART_DELAY, restart_dashboard)
    _restart_timer.daemon = True
    _restart_timer.start()


def live_mount_patch() -> Dict[str, Any]:
    """Strategic merge patch that makes the dashboard read the mirrored config file."""
    container = os.environ["DASHBOARD_CONTAINER"]
    return {
        "spec": {
            "template": {
                "spec": {
                    # The mirrored file lives on a ReadWriteOnce volume: run on the router's node.
                    "affinity": {
                        "podAffinity": {
                            "requiredDuringSchedulingIgnoredDuringExecution": [
                                {
                                    "topologyKey": "kubernetes.io/hostname",
                                    "labelSelector": {"matchLabels": json.loads(os.environ["ROUTER_POD_LABELS"])},
                                }
                            ]
                        }
                    },
                    "volumes": [
                        {"name": LIVE_VOLUME, "persistentVolumeClaim": {"claimName": os.environ["MODELS_CLAIM"]}}
                    ],
                    "containers": [
                        {
                            "name": container,
                            "args": json.loads(os.environ["DASHBOARD_ARGS"]),
                            "volumeMounts": [
                                {
                                    "name": LIVE_VOLUME,
                                    "mountPath": LIVE_MOUNT_PATH,
                                    "subPath": TARGET_DIR.name,
                                    "readOnly": True,
                                }
                            ],
                        }
                    ],
                }
            }
        }
    }


def dashboard_reads_live_file(deployment: Dict[str, Any]) -> bool:
    spec = deployment["spec"]["template"]["spec"]
    if not any(volume.get("name") == LIVE_VOLUME for volume in spec.get("volumes", [])):
        return False
    wanted = json.loads(os.environ["DASHBOARD_ARGS"])
    return any(
        c.get("name") == os.environ["DASHBOARD_CONTAINER"] and c.get("args") == wanted for c in spec["containers"]
    )


def ensure_dashboard_mount() -> None:
    """Patch the dashboard Deployment once its input file exists; a no-op when already patched."""
    if not (TARGET_DIR / MAIN_KEY).exists():
        return
    with request("GET", DASHBOARD_PATH) as response:
        deployment = json.load(response)
    if dashboard_reads_live_file(deployment):
        return
    with request("PATCH", DASHBOARD_PATH, live_mount_patch(), "application/strategic-merge-patch+json"):
        LOG.info("patched dashboard %s to read %s/%s", DASHBOARD, LIVE_MOUNT_PATH, MAIN_KEY)


def reconcile_dashboard_forever() -> None:
    while True:
        try:
            ensure_dashboard_mount()
        except Exception:  # noqa: BLE001 - retry on the next pass
            LOG.exception("could not reconcile dashboard %s", DASHBOARD)
        time.sleep(RECONCILE_INTERVAL)


def apply(data: Dict[str, str]) -> None:
    if MAIN_KEY not in data:
        LOG.warning("ConfigMap has no %s key; nothing synced", MAIN_KEY)
        return
    state = sync_files(data)
    if state == "unchanged":
        return
    LOG.info("synced %s (%s)", ", ".join(sorted(data)), state)
    if state == "changed":
        schedule_restart()


def watch(resource_version: str) -> str:
    query = (
        f"?watch=1&allowWatchBookmarks=true&timeoutSeconds=300&fieldSelector=metadata.name%3D{CONFIGMAP}"
        f"&resourceVersion={resource_version}"
    )
    with request("GET", LIST_PATH + query, timeout=330) as stream:
        for line in stream:
            event = json.loads(line)
            obj = event.get("object", {})
            if event.get("type") == "ERROR":
                raise RuntimeError(obj.get("message", "watch error"))
            resource_version = obj.get("metadata", {}).get("resourceVersion", resource_version)
            if event.get("type") in ("ADDED", "MODIFIED"):
                apply(obj.get("data") or {})
    return resource_version


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    LOG.info("dashboard mode: %s", MODE)
    if MODE == "mount" and DASHBOARD:
        threading.Thread(target=reconcile_dashboard_forever, daemon=True).start()
    while True:
        try:
            with request("GET", f"{LIST_PATH}/{CONFIGMAP}") as response:
                config_map = json.load(response)
            apply(config_map.get("data") or {})
            version = config_map["metadata"]["resourceVersion"]
            while True:
                version = watch(version)
        except Exception:  # noqa: BLE001 - keep running; the next pass re-reads the ConfigMap
            LOG.exception("sync failed; retrying")
            time.sleep(3)


if __name__ == "__main__":
    main()
