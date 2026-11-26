#!/usr/bin/env python3

# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
"""
prepare_dataset.py  --  one-time converter: 'JUNE EVAL' sheet -> cases.jsonl

Reads the expert-annotated 'JUNE EVAL' sheet, translates all Russian annotator
notes to English, parses the free-text golden DDx into structured code+label
entries (while preserving the raw text), and writes the canonical evaluation
dataset as UTF-8 JSON Lines (one case per line).

This script is the *source-of-truth builder*. Downstream, build_splits.py reads
cases.jsonl and emits the per-task splits + flat parquet view.

Usage:  python prepare_dataset.py --src Examples-tests.xlsx [--out-dir .]
"""
import argparse
import json
import re
from pathlib import Path

import openpyxl

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--src", required=True, help="source .xlsx workbook containing the 'JUNE EVAL' sheet")
ap.add_argument(
    "--out-dir",
    type=Path,
    default=Path(__file__).resolve().parent,
    help="directory to write cases.jsonl into (default: this script's directory)",
)
args = ap.parse_args()

SRC = args.src
OUT = args.out_dir
OUT.mkdir(parents=True, exist_ok=True)

DATA_ROWS = range(3, 69)  # rows 3..68 = 66 annotated cases

# ---------------------------------------------------------------------------
# 1. Russian -> English replacements (exact snippets from the source cells).
#    Ordered longest-first so a short phrase never clobbers a longer one that
#    contains it. Only the Russian portion is replaced; English clinical text
#    in the same cell is left untouched.
# ---------------------------------------------------------------------------
RU_EN = [
    (
        "Система плохо распознает текст, там Soap полный, но там вот такой ответ при анализе:",
        "The system recognizes the text poorly; the SOAP is complete, but this is the response it produces on analysis:",
    ),
    (
        "Машина не стала решать, но для травматологии достаточно информации, есть данные рентгена и КТ",
        "The machine did not attempt to solve it, but for traumatology there is sufficient information \u2014 X-ray and CT data are present",
    ),
    (
        "Машина не стала решать, но это психиатрия, здесь достаточно специфической информации.",
        "The machine did not attempt to solve it, but this is a psychiatric case with sufficient specific information.",
    ),
    (
        "Машина не стала решать, но это специфичекий психитарический кейс.",
        "The machine did not attempt to solve it, but this is a specific psychiatric case.",
    ),
    (
        "Машина не стала решать, но это психиатрия.",
        "The machine did not attempt to solve it, but this is a psychiatric case.",
    ),
    (
        "Машина не решила кейс, но это специфический психитарический кейс.",
        "The machine did not solve the case, but this is a specific psychiatric case.",
    ),
    (
        "Машина не реашила. Но это полноценный психитарический кейс.",
        "The machine did not solve it. But this is a complete psychiatric case.",
    ),
    (
        "Машина не решила, но это полноценный психитрический кейс.",
        "The machine did not solve it, but this is a complete psychiatric case.",
    ),
    (
        "Машина не решила, но это полноценный психитарический кейс.",
        "The machine did not solve it, but this is a complete psychiatric case.",
    ),
    (
        "Если не добавить слово-examination-то не анализирует кейс",
        "If the word 'examination' is not added, it does not analyze the case.",
    ),
    ("Машина не решила кейс", "The machine did not solve the case."),
    ("Для Golden DDx :", "Golden DDx:"),
    ("Для Golden DDx:", "Golden DDx:"),
]
CYR = re.compile("[а-яА-ЯёЁ]")


def translate(text):
    if not isinstance(text, str):
        return text
    out = text
    for ru, en in RU_EN:
        # trailing space repairs the seam where a translated Russian sentence
        # is immediately followed by English clinical text with no separator
        repl = en if en.endswith(("\n", " ", ":")) else en + " "
        out = out.replace(ru, repl)
    return out


# ---------------------------------------------------------------------------
# 2. Golden DDx parser: "CODE — Label" / "CODE1/CODE2 — Label" lines -> entries
# ---------------------------------------------------------------------------
ICD = re.compile(r"^[A-Z]\d{2}(?:\.\w+)?$")  # e.g. D63.1, T54.2X1A, R55
SEP = re.compile(r"\s[\u2014\u2013-]\s")  # em / en / hyphen dash, spaced


def parse_golden(raw):
    """Return (structured_entries, cleaned_raw_text)."""
    if not isinstance(raw, str) or not raw.strip():
        return None, None
    raw = translate(raw).strip().strip('"')
    entries, rank = [], 0
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("golden ddx"):
            continue
        parts = SEP.split(line, maxsplit=1)
        if len(parts) == 2:
            left, label = parts[0].strip(), parts[1].strip()
        else:
            # fallback: "CODE[/CODE] Label" with no dash separator
            m = re.match(r"^((?:[A-Z]\d{2}(?:\.\w+)?)(?:\s*[/,]\s*[A-Z]\d{2}(?:\.\w+)?)*)\s+(.+)$", line)
            if not m:
                continue  # not a code-label line; still preserved in raw text
            left, label = m.group(1).strip(), m.group(2).strip()
        codes = [t.strip() for t in re.split(r"[/,]", left) if t.strip()]
        codes = [c for c in codes if ICD.match(c)]
        if not codes:
            continue
        rank += 1
        entries.append({"rank": rank, "icd10": codes, "label": label})
    return (entries or None), raw


# ---------------------------------------------------------------------------
# 3. Small helpers
# ---------------------------------------------------------------------------
def clean_ws(v):
    if not isinstance(v, str):
        return v
    v = re.sub(r"\s+", " ", v).strip()
    return v or None


def as_int(v):
    return int(v) if isinstance(v, (int, float)) else None


def as_text(v):
    if v is None:
        return None
    s = translate(str(v)).strip().strip('"').strip()
    s = re.sub(r"[ \t]{2,}", " ", s)  # collapse space runs, keep newlines
    return s or None


# ---------------------------------------------------------------------------
# 4. Build records
# ---------------------------------------------------------------------------
wb = openpyxl.load_workbook(SRC, data_only=True)
ws = wb["JUNE EVAL"]


def cell(r, c):
    v = ws.cell(r, c).value
    return None if v in (None, "") else v


records: list[dict] = []
for r in DATA_ROWS:
    C = cell(r, 3)  # sufficiency (0/1)
    if C is None:
        continue
    sufficient = bool(int(C))
    soap = as_int(cell(r, 5))  # E  SOAP quality 1-5
    rationale = as_text(cell(r, 4))  # D  explanation

    golden_entries, golden_raw = parse_golden(cell(r, 9))  # I
    F, G, H = as_int(cell(r, 6)), as_int(cell(r, 7)), as_int(cell(r, 8))
    has_rubric = None not in (F, G, H)
    rubric = {"completeness": F, "cleanliness": G, "prioritization": H} if has_rubric else None
    has_golden = golden_entries is not None or golden_raw is not None

    ddx = None
    if has_golden or has_rubric:
        ddx = {"golden_ddx": golden_entries, "golden_ddx_raw": golden_raw, "rubric": rubric}

    review_data = {
        "test_result": as_text(cell(r, 13)),  # M
        "comment": as_text(cell(r, 11)),  # K
        "reference_answer": as_text(cell(r, 14)),  # N
    }
    review: dict | None = review_data if any(review_data.values()) else None

    eval_targets = {
        "sufficiency_classification": True,
        "ddx_precision": sufficient and has_golden,
        "insufficient_degradation": (not sufficient) and has_rubric,
    }

    records.append(
        {
            "id": f"{len(records)+1:04d}",
            "input": {
                "text": as_text(cell(r, 1)),
                "specialty": clean_ws(cell(r, 2)),
                "case_tag": clean_ws(cell(r, 12)),  # L
            },
            "sufficiency": {
                "sufficient": sufficient,
                "soap_quality": soap,
                "rationale": rationale,
            },
            "ddx": ddx,
            "review": review,
            "eval_targets": eval_targets,
            "provenance": {"source_sheet": "JUNE EVAL", "source_row": r},
        }
    )

# ---------------------------------------------------------------------------
# 5. Write cases.jsonl (UTF-8, non-ASCII preserved)
# ---------------------------------------------------------------------------
path = OUT / "cases.jsonl"
with path.open("w", encoding="utf-8") as fh:
    for rec in records:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

# summary
n = len(records)
suf = sum(r["sufficiency"]["sufficient"] for r in records)
prec = sum(r["eval_targets"]["ddx_precision"] for r in records)
deg = sum(r["eval_targets"]["insufficient_degradation"] for r in records)
gold = sum(r["ddx"] is not None and r["ddx"]["golden_ddx"] is not None for r in records)
print(f"Wrote {n} cases -> {path}")
print(f"  sufficient={suf}  insufficient={n-suf}")
print(f"  ddx_precision={prec}  insufficient_degradation={deg}  with_parsed_golden={gold}")
# confirm no residual Cyrillic leaked through
leak = sum(bool(CYR.search(json.dumps(r, ensure_ascii=False))) for r in records)
print(f"  records still containing Cyrillic: {leak}")
