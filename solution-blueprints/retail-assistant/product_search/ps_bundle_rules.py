# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Parser for bundle_rules.md (RT-1 Budget-aware Bundle Optimizer).

bundle_rules.md is the single source of truth for the bundle solver -- a
human-editable Markdown file (no YAML, no code changes needed to retune
weights/slots/profiles for a new catalog). This module turns it into the same
plain dict/list structures the solver expects (see ps_bundle_data.py /
ps_bundle_solver.py), so a domain expert can edit the Markdown directly and a
restart picks it up.

Format is documented inside bundle_rules.md itself; section and column names
there are load-bearing (this parser matches on them by exact heading text).
"""

import logging
import re
from pathlib import Path

log = logging.getLogger("product-search-bundle-optimizer")

_H2_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_H3_RE = re.compile(r"^###\s+(.+?)\s*$", re.MULTILINE)
_NUM_RE = re.compile(r"[-+]?\d*\.?\d+")


class RulesParseError(ValueError):
    """Raised when bundle_rules.md is missing a section/column this parser
    depends on -- fails loudly at startup rather than silently degrading the
    solver's behavior."""


def _split_sections(text: str, pattern: re.Pattern) -> dict:
    """Split `text` into {heading: body} by a heading regex, body being
    everything up to the next heading at the same level (or EOF)."""
    matches = list(pattern.finditer(text))
    sections = {}
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections[m.group(1).strip()] = text[start:end].strip()
    return sections


def _csv_list(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _leading_number(raw: str) -> float:
    m = _NUM_RE.search(raw)
    if not m:
        raise RulesParseError(f"Expected a number in {raw!r}")
    return float(m.group(0))


def _parse_table(body: str) -> list[dict]:
    """Parse a single Markdown table out of `body` (the first pipe-delimited
    table found; anything before/after it -- prose, other tables -- is
    ignored by the caller via targeted section splitting)."""
    lines = [ln.strip() for ln in body.splitlines() if ln.strip().startswith("|")]
    if len(lines) < 2:
        raise RulesParseError(f"No Markdown table found in section body: {body[:80]!r}")
    header = [c.strip().lower().replace(" ", "_") for c in lines[0].strip("|").split("|")]
    rows = []
    for line in lines[2:]:  # lines[1] is the "---|---" separator
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) != len(header):
            raise RulesParseError(f"Row {line!r} has {len(cells)} cell(s), expected {len(header)}")
        rows.append(dict(zip(header, cells)))
    return rows


def _parse_pair_list(raw: str) -> list[frozenset]:
    """'A x B, C x D' -> [frozenset({A, B}), frozenset({C, D})]"""
    pairs = []
    for chunk in _csv_list(raw):
        parts = [p.strip() for p in chunk.split(" x ")]
        if len(parts) != 2:
            raise RulesParseError(f"Expected 'A x B' pair, got {chunk!r}")
        pairs.append(frozenset(parts))
    return pairs


def _parse_named_values(raw: str) -> dict:
    """'Coastal: 1.0, Boho: 0.4' -> {'Coastal': 1.0, 'Boho': 0.4}"""
    out = {}
    for chunk in _csv_list(raw):
        if ":" not in chunk:
            raise RulesParseError(f"Expected 'Name: value', got {chunk!r}")
        name, value = chunk.split(":", 1)
        out[name.strip()] = _leading_number(value)
    return out


def _parse_slots(body: str) -> dict:
    return {row["slot"]: {"categories": _csv_list(row["categories"])} for row in _parse_table(body)}


def _parse_slot_overrides(body: str) -> list[dict]:
    return [{"keyword": row["keyword"], "slot": row["slot"]} for row in _parse_table(body)]


def _parse_formality_base(body: str) -> dict:
    return {row["category"]: int(_leading_number(row["value"])) for row in _parse_table(body)}


def _parse_formality_adjust(body: str) -> list[dict]:
    return [{"keyword": row["keyword"], "delta": int(_leading_number(row["delta"]))} for row in _parse_table(body)]


def _parse_color_families(body: str) -> dict:
    return {row["family"]: _csv_list(row["colors"]) for row in _parse_table(body)}


def _parse_pattern_load(body: str) -> dict:
    default_match = re.search(r"default_printed:\s*(\d+)", body)
    if not default_match:
        raise RulesParseError("Pattern load section missing 'default_printed: N'")
    loud = [row["loud_print"] for row in _parse_table(body)]
    return {"default_printed": int(default_match.group(1)), "loud": loud}


def _parse_soft(body: str) -> tuple[list[dict], dict]:
    """Returns (rules, subsections) -- subsections holds the ### Mood/Color
    clash pair lists that live inside this section."""
    subsections = _split_sections(body, _H3_RE)
    table_body = body[: body.find("###")] if "###" in body else body
    rules = []
    for row in _parse_table(table_body):
        rules.append(
            {
                "id": row["id"],
                "scope": row["scope"],
                "weight": _leading_number(row["weight"]),
                "explain": row["explain"],
            }
        )
    return rules, subsections


def _parse_profiles(body: str) -> dict:
    subsections = _split_sections(body, _H3_RE)
    table_body = body[: body.find("###")] if "###" in body else body
    profiles = {}
    for row in _parse_table(table_body):
        profiles[row["key"]] = {
            "label": row["label"],
            "require": _csv_list(row["require"]),
            "optional": _csv_list(row["optional"]),
            "forbid": _csv_list(row["forbid"]),
            "formality": [int(_leading_number(row["formality_min"])), int(_leading_number(row["formality_max"]))],
            "mood_bonus": {},
        }
    for heading, sub_body in subsections.items():
        # heading looks like "Mood bonus -- beach_day"
        if not heading.lower().startswith("mood bonus"):
            continue
        key = heading.split("--", 1)[-1].strip()
        if key not in profiles:
            raise RulesParseError(f"Mood bonus section references unknown profile {key!r}")
        profiles[key]["mood_bonus"] = _parse_named_values(sub_body)
    return profiles


def _parse_objectives(body: str) -> dict:
    objectives = {}
    for row in _parse_table(body):
        objectives[row["key"]] = {
            "label": row["label"],
            "price_pull": _leading_number(row["price_pull"]),
            "price_penalty_per_100": _leading_number(row.get("price_penalty_per_100", "0")),
            "accessory_bonus": _leading_number(row["accessory_bonus"]),
            "loud_print_bonus": _leading_number(row.get("loud_print_bonus", "0")),
        }
    return objectives


_REQUIRED_SECTIONS = (
    "Slots",
    "Slot overrides",
    "Formality base",
    "Formality adjust",
    "Color families",
    "Pattern load",
    "Soft rules",
    "Profiles",
    "Objectives",
)


def parse_rules_md(path: str) -> dict:
    """Parse bundle_rules.md at `path` into the RULES dict consumed by
    ps_bundle_data.py / ps_bundle_solver.py. Raises RulesParseError (loudly,
    at startup) if a required section/column is missing -- a silently
    half-loaded rules file would make the solver wrong in ways that are hard
    to notice from its output alone."""
    text = Path(path).read_text(encoding="utf-8")

    catalog_match = re.search(r"^catalog:\s*(\S+)\s*$", text, re.MULTILINE)
    if not catalog_match:
        raise RulesParseError("bundle_rules.md is missing the top-level 'catalog: <filename>' line")

    # Optional -- an older rules file without this line just runs with no
    # quality floor (0.0), rather than failing to parse.
    min_score_match = re.search(r"^min_coherence_score:\s*([-\d.]+)\s*$", text, re.MULTILINE)
    min_coherence_score = float(min_score_match.group(1)) if min_score_match else 0.0

    sections = _split_sections(text, _H2_RE)
    missing = [s for s in _REQUIRED_SECTIONS if s not in sections]
    if missing:
        raise RulesParseError(f"bundle_rules.md is missing required section(s): {missing}")

    soft_rules, soft_sub = _parse_soft(sections["Soft rules"])
    mood_clash = _parse_pair_list(soft_sub.get("Mood clash pairs", ""))
    color_clash = _parse_pair_list(soft_sub.get("Color clash pairs", ""))
    slots = _parse_slots(sections["Slots"])
    profiles = _parse_profiles(sections["Profiles"])
    objectives = _parse_objectives(sections["Objectives"])

    rules = {
        "catalog": catalog_match.group(1).strip(),
        "min_coherence_score": min_coherence_score,
        "slots": slots,
        "slot_overrides": _parse_slot_overrides(sections["Slot overrides"]),
        "enrich": {
            "formality_base": _parse_formality_base(sections["Formality base"]),
            "formality_adjust": _parse_formality_adjust(sections["Formality adjust"]),
            "color_families": _parse_color_families(sections["Color families"]),
            "pattern_load": _parse_pattern_load(sections["Pattern load"]),
        },
        "soft": soft_rules,
        "mood_clash_pairs": mood_clash,
        "color_clash_pairs": color_clash,
        "profiles": profiles,
        "objectives": objectives,
    }

    log.info(
        "product-search-bundle-optimizer: rules loaded from %s "
        "(slots=%d, soft_rules=%d, profiles=%d, objectives=%d, mood_clash=%d, color_clash=%d, "
        "min_coherence_score=%.2f)",
        path,
        len(slots),
        len(soft_rules),
        len(profiles),
        len(objectives),
        len(mood_clash),
        len(color_clash),
        min_coherence_score,
    )
    return rules
