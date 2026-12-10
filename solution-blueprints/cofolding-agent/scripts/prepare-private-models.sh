#!/usr/bin/env bash

# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# Restore the private ADMET and RetroDMTA model weights from a model archive
# into <blueprint>/models/, so that the two private images can be built.
#
# The weights are NOT redistributable and are NOT in this repository. You must
# obtain the archive from its owner; this script only unpacks and checks it.
# No download location is hardcoded on purpose.
#
# After a successful run:
#   docker compose -f docker/build.private.yaml build

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
BLUEPRINT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
MODELS_DIR="${BLUEPRINT_DIR}/models"

usage() {
    cat <<'EOF'
Usage: scripts/prepare-private-models.sh <model-archive> [--force]

Unpacks the private model archive into <blueprint>/models/ and verifies that
the layout matches what the ADMET and RetroDMTA predictors load at runtime.

Arguments:
  <model-archive>   Path to the model archive (.zip, .tar.gz, .tgz or .tar).
                    Obtain it from the model owner; it is not published.

Options:
  --force           Replace models/admet and models/retrodmta if they exist.
  -h, --help        Show this help and exit.

Result:
  models/admet/       weights for services/admet-predictor
  models/retrodmta/   weights for services/retrodmta-predictor

Both directories are gitignored. Never commit them.
EOF
}

die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

info() {
    printf '==> %s\n' "$*"
}

warn() {
    printf 'WARNING: %s\n' "$*" >&2
}

# ---------------------------------------------------------------- arguments
ARCHIVE=""
FORCE=0

while [ "$#" -gt 0 ]; do
    case "$1" in
        -h|--help)
            usage
            exit 0
            ;;
        --force)
            FORCE=1
            ;;
        -*)
            usage >&2
            die "unknown option: $1"
            ;;
        *)
            [ -n "${ARCHIVE}" ] && { usage >&2; die "unexpected extra argument: $1"; }
            ARCHIVE="$1"
            ;;
    esac
    shift
done

[ -n "${ARCHIVE}" ] || { usage >&2; die "no model archive given"; }
[ -f "${ARCHIVE}" ] || die "archive not found: ${ARCHIVE}"
ARCHIVE="$(cd -- "$(dirname -- "${ARCHIVE}")" && pwd)/$(basename -- "${ARCHIVE}")"

for d in admet retrodmta; do
    if [ -e "${MODELS_DIR}/${d}" ] && [ "${FORCE}" -eq 0 ]; then
        die "${MODELS_DIR}/${d} already exists. Re-run with --force to replace it."
    fi
done

# ---------------------------------------------------------------- unpack
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "${TMP_DIR}"; }
trap cleanup EXIT

info "Unpacking ${ARCHIVE}"
case "${ARCHIVE}" in
    *.zip)
        command -v unzip >/dev/null 2>&1 || die "unzip is not installed"
        unzip -q "${ARCHIVE}" -d "${TMP_DIR}"
        ;;
    *.tar.gz|*.tgz|*.tar)
        command -v tar >/dev/null 2>&1 || die "tar is not installed"
        tar -xf "${ARCHIVE}" -C "${TMP_DIR}"
        ;;
    *)
        die "unsupported archive type: ${ARCHIVE} (expected .zip, .tar.gz, .tgz or .tar)"
        ;;
esac

# Find the directory that holds admet/ and retrodmta/. Archives are often
# wrapped in one or two extra top-level directories (models/, dd_agentic/, a
# release name, ...), so search a few levels down instead of assuming.
SRC_ROOT=""
while IFS= read -r candidate; do
    if [ -d "${candidate}/admet" ] && [ -d "${candidate}/retrodmta" ]; then
        SRC_ROOT="${candidate}"
        break
    fi
done <<EOF
$(find "${TMP_DIR}" -maxdepth 4 -type d | sort)
EOF

if [ -z "${SRC_ROOT}" ]; then
    printf 'ERROR: the archive does not contain both an admet/ and a retrodmta/ directory.\n' >&2
    printf 'Top of the extracted tree:\n' >&2
    find "${TMP_DIR}" -maxdepth 3 | sed -e "s|^${TMP_DIR}|  .|" | head -40 >&2
    exit 1
fi

info "Found model root: ${SRC_ROOT#"${TMP_DIR}"/}"

# ---------------------------------------------------------------- install
mkdir -p "${MODELS_DIR}"
for d in admet retrodmta; do
    rm -rf "${MODELS_DIR:?}/${d}"
    cp -a "${SRC_ROOT}/${d}" "${MODELS_DIR}/${d}"
done
info "Installed into ${MODELS_DIR}"

# ---------------------------------------------------------------- verify
FAILED=0

require_file() {
    # require_file <path> <why>
    if [ ! -f "$1" ]; then
        printf 'MISSING FILE: %s\n            (%s)\n' "${1#"${BLUEPRINT_DIR}"/}" "$2" >&2
        FAILED=1
    fi
}

require_dir() {
    if [ ! -d "$1" ]; then
        printf 'MISSING DIR:  %s\n            (%s)\n' "${1#"${BLUEPRINT_DIR}"/}" "$2" >&2
        FAILED=1
    fi
}

info "Checking the ADMET layout (MODELS_DIR=/app/models is models/admet)"
A="${MODELS_DIR}/admet"

# core.py: _gnn("cp", "chemprop_mtl") and _gnn("ce", "chemeleon_mtl")
require_file "${A}/chemprop_mtl/best.pt"  "admet_predictor.core._gnn('cp', 'chemprop_mtl')"
require_file "${A}/chemeleon_mtl/best.pt" "admet_predictor.core._gnn('ce', 'chemeleon_mtl')"

# core.py: sorted((MODELS_DIR / "xgb" / ep).glob("seed*.pkl"))
for ep in logp logd aqueous_solubility kinetic_solubility \
          caco2_permeability efflux_mdck efflux_caco2; do
    if [ -d "${A}/xgb/${ep}" ]; then
        # shellcheck disable=SC2012
        n="$(ls -1 "${A}/xgb/${ep}"/seed*.pkl 2>/dev/null | wc -l)"
        if [ "${n}" -eq 0 ]; then
            printf 'EMPTY:        models/admet/xgb/%s has no seed*.pkl\n' "${ep}" >&2
            FAILED=1
        fi
    else
        require_dir "${A}/xgb/${ep}" "admet_predictor.core._predict_xgb endpoint '${ep}'"
    fi
done

# core.py: applicability domain. Loaded only when train_avalon_bits.npy exists,
# so a partial set is a silent downgrade rather than a crash - warn loudly.
if [ -f "${A}/ad/train_avalon_bits.npy" ]; then
    require_file "${A}/ad/train_embeddings.npy" "applicability domain (latent cosine)"
    require_file "${A}/ad/thresholds.json"      "applicability domain thresholds"
else
    warn "models/admet/ad/train_avalon_bits.npy is absent: the applicability domain will be disabled."
fi

info "Checking the RetroDMTA layout (MODELS_DIR=/app/models is models/retrodmta)"
R="${MODELS_DIR}/retrodmta"

# core.py: MANIFEST = json.load(open(MODELS_DIR / "manifest.json")) at import
# time - without it the module cannot even be imported.
require_file "${R}/manifest.json" "retrodmta_predictor.core MANIFEST (read at import)"

if [ -f "${R}/manifest.json" ] && command -v python3 >/dev/null 2>&1; then
    if ! python3 - "${R}" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
try:
    manifest = json.loads((root / "manifest.json").read_text())
except Exception as exc:                                 # noqa: BLE001
    print(f"BAD MANIFEST: models/retrodmta/manifest.json is not valid JSON: {exc}")
    sys.exit(1)

problems = []
for key in ("general_endpoints", "endpoint_meta", "targets"):
    if key not in manifest:
        problems.append(f"manifest.json has no '{key}' key")

targets = manifest.get("targets") or {}
if not targets:
    problems.append("manifest.json lists no targets")

# retrodmta_predictor.core.predict() defaults to method="ensemble", which needs
# ALL THREE methods present per window: _get_xgb() reads xgb/<endpoint>.pkl for
# every endpoint of the target, and _get_gnn() reads chemprop.pt and
# chemeleon.pt. A missing component is not an error there - it is dropped from
# the mean, and a window with nothing left returns mean=None. So check for the
# complete ensemble here, and name exactly what is absent.
for target, spec in targets.items():
    endpoints = spec.get("endpoints") or []
    if not endpoints:
        problems.append(f"manifest.json: target {target} lists no endpoints")
    for window in (spec.get("windows") or {}):
        wdir = root / target / f"w{int(window):02d}"
        rel = wdir.relative_to(root.parent.parent)
        if not wdir.is_dir():
            problems.append(f"missing {rel} (target {target}, window {window})")
            continue
        missing = [f"{comp}.pt" for comp in ("chemprop", "chemeleon")
                   if not (wdir / f"{comp}.pt").is_file()]
        missing_xgb = [ep for ep in endpoints
                       if not (wdir / "xgb" / f"{ep}.pkl").is_file()]
        if missing_xgb:
            shown = ", ".join(f"xgb/{ep}.pkl" for ep in missing_xgb[:6])
            if len(missing_xgb) > 6:
                shown += f", ... ({len(missing_xgb)} endpoints in total)"
            missing.append(shown)
        elif not endpoints and not any((wdir / "xgb").glob("*.pkl")):
            missing.append("xgb/<endpoint>.pkl")
        if missing:
            problems.append(f"{rel} is incomplete for the default method='ensemble': "
                            f"missing {', '.join(missing)}")

if problems:
    for p in problems[:30]:
        print(f"LAYOUT:       {p}")
    if len(problems) > 30:
        print(f"LAYOUT:       ... and {len(problems) - 30} more")
    sys.exit(1)

print(f"              manifest OK: {len(targets)} target(s), "
      f"{sum(len(s.get('windows') or {}) for s in targets.values())} window(s)")
PY
    then
        FAILED=1
    fi
elif [ -f "${R}/manifest.json" ]; then
    warn "python3 is not available: skipping the manifest-driven target/window check."
fi

if [ "${FAILED}" -ne 0 ]; then
    cat >&2 <<EOF

The archive unpacked, but the layout is not what the predictors load.
Expected, relative to ${MODELS_DIR#"${BLUEPRINT_DIR}"/}/ :

  admet/chemprop_mtl/best.pt
  admet/chemeleon_mtl/best.pt
  admet/xgb/<endpoint>/seed*.pkl        (7 endpoints)
  admet/ad/{train_avalon_bits.npy,train_embeddings.npy,thresholds.json}   (optional)
  retrodmta/manifest.json
  retrodmta/<TARGET>/w<NN>/chemprop.pt
  retrodmta/<TARGET>/w<NN>/chemeleon.pt
  retrodmta/<TARGET>/w<NN>/xgb/<endpoint>.pkl   (one per endpoint of the target)

All three RetroDMTA components are required per window: the predictor defaults
to method="ensemble" and averages them. A window that holds only some of them
passes silently today and then returns empty predictions.

Check that you have the right archive, then re-run with --force.
EOF
    exit 1
fi

cat <<EOF

Models are ready.

  ${MODELS_DIR#"${BLUEPRINT_DIR}"/}/admet
  ${MODELS_DIR#"${BLUEPRINT_DIR}"/}/retrodmta

Both are gitignored. Next, from the blueprint root:

  export REGISTRY=my-registry.example.com ORG=my-org TAG=1.0.0
  docker compose -f docker/build.private.yaml build
  docker compose -f docker/build.private.yaml push
EOF
