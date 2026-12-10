# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""TTP management tools: create, update, get, list, delete.

Provides the implementation behind the MCP ``create_ttp``,
``update_ttp``, ``get_ttp``, ``list_ttps``, and ``delete_ttp`` tools.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from pydantic import ValidationError
from reinvent4_mcp.config import get_config
from reinvent4_mcp.ttp.mapper import target_sequence
from reinvent4_mcp.ttp.schema import TTP, TargetConfig
from reinvent4_mcp.ttp.store import TTPStore

logger = logging.getLogger(__name__)

_store: TTPStore | None = None


def _get_store() -> TTPStore:
    global _store
    if _store is None:
        config = get_config()
        _store = TTPStore(config.ttp.storage_dir)
    return _store


def reset_store() -> None:
    """Discard the cached store (for tests)."""
    global _store
    _store = None


def _structure_problem(ttp: TTP) -> str | None:
    """Why the target's structure file cannot give a sequence, if it cannot."""
    if not (ttp.target and ttp.target.structure_path):
        return None
    try:
        target_sequence(ttp.target)
    except ValueError as exc:
        return str(exc)
    return None


def _target_fields_beside_target(ttp_data: dict[str, Any]) -> dict[str, Any]:
    """Remove target fields set to null at the top level of a TTP.

    A model that closes ``target`` too early leaves its other fields beside
    it, as in ``{"target": {"protein_sequence": ...}, "pdb_id": null}``.  A
    null field beside ``target`` is the same as an absent one, so it is
    removed.  A target field with a value, or a null one without ``target``
    beside it, is refused with the place where it belongs: an update such as
    ``{"pdb_id": null}`` would otherwise change nothing and report success.
    """
    misplaced = sorted(key for key in ttp_data if key in TargetConfig.model_fields)
    refused = [key for key in misplaced if ttp_data[key] is not None or "target" not in ttp_data]
    if refused:
        raise ValueError(
            f"The keys {refused} are fields of the target and are at the top level of the TTP. "
            f'Put them inside "target".'
        )
    return {key: item for key, item in ttp_data.items() if key not in misplaced}


def _exclusive_target_fields(updates: dict[str, Any]) -> dict[str, Any]:
    """Setting one of protein_sequence / structure_path clears the other.

    When both are given, structure_path is kept: the sequence is read from
    the structure.  Null target fields beside ``target`` are removed first.
    """
    updates = _target_fields_beside_target(updates)
    target = updates.get("target")
    if not isinstance(target, dict):
        return updates
    target = dict(target)
    if target.get("structure_path"):
        target["protein_sequence"] = None
    elif target.get("protein_sequence") and "structure_path" not in target:
        target["structure_path"] = None
        target.setdefault("structure_chain", None)
    return {**updates, "target": target}


def _resolve_configured_service_urls(ttp_data: dict[str, Any]) -> dict[str, Any]:
    """Add the configured URL to external objectives of enabled services that omit it."""
    scoring = ttp_data.get("scoring")
    if not isinstance(scoring, dict) or not isinstance(scoring.get("objectives"), list):
        return ttp_data

    enabled_services = get_config().enabled_external_services
    objectives = []
    for objective in scoring["objectives"]:
        if not isinstance(objective, dict):
            objectives.append(objective)
            continue
        resolved = dict(objective)
        if resolved.get("type") == "external" and not resolved.get("service_url"):
            service_url = enabled_services.get(resolved.get("service"))
            if service_url:
                resolved["service_url"] = service_url
        objectives.append(resolved)

    return {**ttp_data, "scoring": {**scoring, "objectives": objectives}}


#: Identity given to a TTP that is used once and never stored.  ``id`` and
#: ``name`` identify a TTP in the store, but the schema is shared with the
#: stored form and asks for both.
INLINE_TTP_ID = "inline"
INLINE_TTP_NAME = "Inline TTP"


def _prepare_inline_ttp(ttp_data: dict[str, Any]) -> dict[str, Any]:
    """Complete an inline TTP the way ``create_ttp`` completes a stored one.

    The caller is told to name an enabled service and not to write its URL,
    so the configured URL is filled in here.  An inline TTP is never stored,
    so a missing ``id`` or ``name`` gets a placeholder.  Values the caller
    supplied are kept.
    """
    prepared = _exclusive_target_fields(_resolve_configured_service_urls(ttp_data))
    if not prepared.get("id"):
        prepared = {**prepared, "id": INLINE_TTP_ID}
    if not prepared.get("name"):
        prepared = {**prepared, "name": INLINE_TTP_NAME}
    return prepared


_MAX_REPORTED_FIELDS = 5


def _describe_invalid_ttp(exc: Exception, subject: str) -> str:
    """Name each field that failed validation, with what was expected there."""
    if not isinstance(exc, ValidationError):
        return f"{subject}: {exc}"
    errors = exc.errors()
    lines = []
    for error in errors[:_MAX_REPORTED_FIELDS]:
        path = ".".join(str(part) for part in error["loc"]) or "(top level)"
        got = "" if error["type"] == "missing" else f" (got {_shorten(error.get('input'))})"
        lines.append(f"  - {path}: {error['msg']}{got}")
    more = len(errors) - len(lines)
    if more > 0:
        lines.append(f"  - and {more} more")
    header = f"{subject}: {len(errors)} field(s) failed validation."
    footer = "Correct these fields and send the TTP again. The schema is in the create_ttp description."
    return "\n".join([header, *lines, footer])


def _shorten(value: Any, limit: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def create_ttp(ttp_data: dict[str, Any]) -> dict[str, Any]:
    """Validate and persist a new TTP.

    Returns a summary on success or an ``{"error": ...}`` dict on failure.
    """
    try:
        ttp = TTP.model_validate(_exclusive_target_fields(_resolve_configured_service_urls(ttp_data)))
    except Exception as exc:
        return {"error": _describe_invalid_ttp(exc, "Invalid TTP")}
    problem = _structure_problem(ttp)
    if problem:
        return {"error": f"Invalid TTP target: {problem}"}

    try:
        created = _get_store().create(ttp)
    except FileExistsError:
        return {
            "error": (
                f"TTP '{ttp.id}' already exists, so nothing was created. To change it, call "
                f"update_ttp(ttp_id='{ttp.id}', updates={{...}}) with only the fields to change; "
                f"call get_ttp to see its current definition."
            )
        }

    return {
        "status": "created",
        "id": created.id,
        "name": created.name,
        "version": created.version,
        "ttp": created.model_dump(mode="json"),
    }


def update_ttp(ttp_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Apply a partial update to an existing TTP.

    Version is auto-incremented.  The returned dict contains the full
    updated TTP so the agent can inspect the result.
    """
    try:
        updated = _get_store().update(ttp_id, _exclusive_target_fields(_resolve_configured_service_urls(updates)))
    except FileNotFoundError as exc:
        return {"error": str(exc)}
    except Exception as exc:
        return {"error": f"Invalid update: {exc}"}

    result = {
        "status": "updated",
        "id": updated.id,
        "name": updated.name,
        "version": updated.version,
        "ttp": updated.model_dump(mode="json"),
    }
    problem = _structure_problem(updated)
    if problem:
        result["warning"] = f"The target structure cannot be read yet: {problem}"
    return result


def get_ttp(
    ttp_id: str,
    version: Optional[int] = None,
) -> dict[str, Any]:
    """Retrieve a TTP by ID, optionally at a specific historical version."""
    try:
        ttp = _get_store().get(ttp_id, version=version)
    except FileNotFoundError as exc:
        return {"error": str(exc)}
    return ttp.model_dump(mode="json")


def list_ttps() -> list[dict[str, Any]]:
    """List all stored TTPs (latest versions only, summary metadata)."""
    return _get_store().list_all()


def delete_ttp(ttp_id: str) -> dict[str, Any]:
    """Delete a TTP and its version history."""
    try:
        _get_store().delete(ttp_id)
    except FileNotFoundError as exc:
        return {"error": str(exc)}
    return {"status": "deleted", "id": ttp_id}


def resolve_ttp(
    ttp_id: Optional[str] = None,
    ttp_data: Optional[dict[str, Any]] = None,
) -> TTP | dict[str, Any]:
    """Resolve a TTP from either an ID (stored) or inline data.

    Returns a validated ``TTP`` instance on success or an
    ``{"error": ...}`` dict on failure.
    """
    if ttp_id and ttp_data:
        return {"error": "Provide either ttp_id or ttp (inline), not both."}
    if ttp_id:
        try:
            return _get_store().get(ttp_id)
        except FileNotFoundError:
            known = ", ".join(f"'{entry['id']}'" for entry in _get_store().list_all())
            options = (
                f"Existing TTP ids: {known}. Use one of them" if known else "No TTPs are stored yet. Call create_ttp"
            )
            return {"error": f"TTP '{ttp_id}' not found. {options}, or pass an inline 'ttp'."}
    if ttp_data:
        try:
            return TTP.model_validate(_prepare_inline_ttp(ttp_data))
        except Exception as exc:
            return {"error": _describe_invalid_ttp(exc, "Invalid inline TTP")}
    return {"error": "Provide either ttp_id or ttp (inline TTP definition)."}
