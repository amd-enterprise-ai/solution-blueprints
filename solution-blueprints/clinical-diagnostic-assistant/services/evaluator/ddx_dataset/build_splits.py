#!/usr/bin/env python3

# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
"""
build_splits.py  --  regenerate all derived artifacts from cases.jsonl

  cases.jsonl  (canonical, hand-editable)   ── source of truth
        │
        ├─ validate every record against schema.json
        ├─ splits/sufficiency.jsonl              (eval_targets.sufficiency_classification)
        ├─ splits/ddx_precision.jsonl            (eval_targets.ddx_precision)
        ├─ splits/insufficient_degradation.jsonl (eval_targets.insufficient_degradation)
        └─ cases.parquet                         (flat table for pandas / analysis)

Everything under splits/ and cases.parquet is DERIVED — never hand-edit it.
Edit cases.jsonl and re-run this script.

Usage:  python build_splits.py [--dir .]
Deps:   jsonschema, pandas, pyarrow  (preinstalled)
"""
import argparse
import json
import sys
from pathlib import Path


def load_cases(p):
    with p.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def validate(cases, schema_path):
    try:
        import jsonschema
    except ImportError:
        print("! jsonschema not installed; skipping validation", file=sys.stderr)
        return
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    v = jsonschema.Draft7Validator(schema)
    errs = 0
    for c in cases:
        for e in v.iter_errors(c):
            errs += 1
            print(f"  SCHEMA ERROR id={c.get('id', '?')}: {e.message}", file=sys.stderr)
    # cross-field invariants the schema can't express
    for c in cases:
        et = c["eval_targets"]
        if et["ddx_precision"] and not (
            c["sufficiency"]["sufficient"] and c["ddx"] and c["ddx"]["golden_ddx"] is not None
        ):
            errs += 1
            print(f"  INVARIANT id={c['id']}: ddx_precision but no golden/insufficient", file=sys.stderr)
        if et["insufficient_degradation"] and not (
            (not c["sufficiency"]["sufficient"]) and c["ddx"] and c["ddx"]["rubric"]
        ):
            errs += 1
            print(f"  INVARIANT id={c['id']}: degradation flag but sufficient or no rubric", file=sys.stderr)
    if errs:
        sys.exit(f"Validation failed with {errs} error(s).")
    print(f"  validated {len(cases)} records OK")


def write_jsonl(cases, path):
    with path.open("w", encoding="utf-8") as fh:
        for c in cases:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")


def flatten(c):
    d, r = c.get("ddx") or {}, (c.get("ddx") or {}).get("rubric") or {}
    golden = d.get("golden_ddx") or []
    return {
        "id": c["id"],
        "specialty": c["input"]["specialty"],
        "case_tag": c["input"]["case_tag"],
        "input_len_chars": len(c["input"]["text"] or ""),
        "sufficient": c["sufficiency"]["sufficient"],
        "soap_quality": c["sufficiency"]["soap_quality"],
        "completeness": r.get("completeness"),
        "cleanliness": r.get("cleanliness"),
        "prioritization": r.get("prioritization"),
        "n_golden_dx": len(golden) if golden else None,
        "has_golden": bool(golden),
        "has_rubric": bool(r),
        "t_sufficiency": c["eval_targets"]["sufficiency_classification"],
        "t_ddx_precision": c["eval_targets"]["ddx_precision"],
        "t_degradation": c["eval_targets"]["insufficient_degradation"],
        "source_row": c["provenance"]["source_row"],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=".")
    a = ap.parse_args()
    root = Path(a.dir)
    cases = load_cases(root / "cases.jsonl")
    print(f"Loaded {len(cases)} cases")

    validate(cases, root / "schema.json")

    splits_dir = root / "splits"
    splits_dir.mkdir(exist_ok=True)
    HEADER = {"_generated": "DERIVED from cases.jsonl by build_splits.py — do not edit"}
    for key, fname in [
        ("sufficiency_classification", "sufficiency.jsonl"),
        ("ddx_precision", "ddx_precision.jsonl"),
        ("insufficient_degradation", "insufficient_degradation.jsonl"),
    ]:
        subset = [c for c in cases if c["eval_targets"][key]]
        path = splits_dir / fname
        with path.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps(HEADER, ensure_ascii=False) + "\n")
            for c in subset:
                fh.write(json.dumps(c, ensure_ascii=False) + "\n")
        print(f"  splits/{fname}: {len(subset)} cases")

    try:
        import pandas as pd

        df = pd.DataFrame(flatten(c) for c in cases)
        df.to_parquet(root / "cases.parquet", index=False)
        print(f"  cases.parquet: {df.shape[0]} rows x {df.shape[1]} cols")
    except Exception as e:  # pragma: no cover
        print(f"! parquet skipped: {e}", file=sys.stderr)

    print("Done.")


if __name__ == "__main__":
    main()
