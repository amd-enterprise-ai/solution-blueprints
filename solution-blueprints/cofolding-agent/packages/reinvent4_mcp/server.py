# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Drug Discovery MCP Server entry point.

Exposes REINVENT4 drug design capabilities via the Model Context Protocol
using stdio transport. Provides tools for scoring molecules, discovering
available components/models, and (in later phases) running RL optimization.
"""

from __future__ import annotations

import functools
import inspect
import json
import logging
import math
import re
import sys
import types
import typing
from typing import Annotated, Any, Callable

import anyio
from mcp.server.fastmcp import FastMCP
from pydantic import BeforeValidator, Field
from reinvent4_mcp import __version__
from reinvent4_mcp.config import get_config
from reinvent4_mcp.utils import ensure_reinvent4_importable

logger = logging.getLogger("reinvent4_mcp")

#: The JSON Schema type names a model copies when it echoes the schema back.
_SCHEMA_TYPE_NAMES = frozenset({"object", "array", "string", "number", "integer", "boolean", "null"})


def _unwrap_schema_envelope(value: Any) -> Any:
    """Unwrap an argument a model described instead of supplied.

    Some models answer a schema by repeating it around the value, so the
    argument arrives one level down::

        {"ttp": {"type": "object", "value": {"id": "brd4-opt", ...}}}

    Validation would then report the envelope's missing fields. The test is
    narrow: the keys ``type`` and ``value``, and a ``type`` that names a JSON
    Schema type. A real argument carries its own fields, so it cannot match.

    A model can also close an object ``value`` too early and write the rest
    of the object beside it::

        {"type": "object", "value": {"target": {...}}, "scoring": {...}}

    The keys beside ``value`` are then merged into it, unless a key is in
    both with different content.
    """
    if not isinstance(value, dict) or not {"type", "value"} <= set(value):
        return value
    if value["type"] not in _SCHEMA_TYPE_NAMES:
        return value
    inner = value["value"]
    others = {key: item for key, item in value.items() if key not in ("type", "value")}
    if not others:
        return inner
    if isinstance(inner, dict):
        if all(inner.get(key, item) == item for key, item in others.items()):
            return {**inner, **others}
        _reject_split_envelope(sorted(others))
    if value["type"] == "array" and isinstance(inner, list):
        _reject_split_envelope(sorted(others))
    return value


def _reject_split_envelope(others: list[str]) -> typing.NoReturn:
    """Explain an envelope whose keys beside ``value`` cannot be merged into it.

    Validation would only say that ``type`` and ``value`` are not allowed.
    """
    raise ValueError(
        f'This argument is wrapped as {{"type": ..., "value": ...}}, and the keys {others} are beside '
        f'"value" instead of in it. Send the value itself, with all of its fields in it, not wrapped.'
    )


def _unwrap_envelope_argument(value: Any) -> Any:
    """Unwrap a schema envelope given for an argument of any type.

    A plain string, number or boolean can come wrapped too, as
    ``{"type": "string", "value": "brd4-opt"}``, and so can a JSON string
    that holds such an envelope.  Any other string is left as it is.
    """
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            decoded = json.loads(value)
        except ValueError:
            return value
        if isinstance(decoded, dict) and set(decoded) == {"type", "value"} and decoded["type"] in _SCHEMA_TYPE_NAMES:
            return decoded["value"]
        return value
    return _unwrap_schema_envelope(value)


#: Applied to every tool argument by :func:`tool`.
EnvelopeArgument = BeforeValidator(_unwrap_envelope_argument)


_ABSENT_WORDS = frozenset({"", "null", "none", "nil"})
_INTEGER_TEXT = re.compile(r"[+-]?\d+")


def _member_types(annotation: Any) -> set[Any]:
    """The types a parameter accepts, with ``Annotated`` and unions taken apart."""
    if typing.get_origin(annotation) is Annotated:
        return _member_types(typing.get_args(annotation)[0])
    if typing.get_origin(annotation) in (typing.Union, types.UnionType):
        return {member for arg in typing.get_args(annotation) for member in _member_types(arg)}
    return {annotation}


def scalar_argument(annotation: Any) -> BeforeValidator:
    """A validator that reads text a model sent for a number, a boolean or an absent value.

    Weak models send every argument as a string: ``"300"`` for an integer,
    ``"true"`` for a boolean, ``"null"``, ``"None"`` or ``""`` for an omitted
    optional.  What the parameter's type allows decides what the text means:

    - an optional parameter reads ``""``, ``null``, ``none`` and ``nil`` (any case) as None;
    - an integer reads digits, or a whole number written with a decimal point (``"300.0"``);
    - a float reads any finite number;
    - a boolean reads ``true`` and ``false`` (any case).

    Text a numeric parameter cannot read is rejected with the value named.  A
    parameter that also accepts a string keeps any other text unchanged; the
    absent words above still become None first.  Every other type is left to
    validation.
    """
    members = _member_types(annotation)
    optional = type(None) in members
    takes_text = str in members
    numeric = [kind for kind in (int, float) if kind in members]

    def coerce(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        text = value.strip()
        if optional and text.lower() in _ABSENT_WORDS:
            return None
        if takes_text:
            return value
        if bool in members and text.lower() in ("true", "false"):
            return text.lower() == "true"
        if int in members and _INTEGER_TEXT.fullmatch(text):
            return int(text)
        if numeric:
            try:
                number = float(text)
            except ValueError:
                number = math.nan
            if math.isfinite(number):
                if float in members:
                    return number
                if number.is_integer():
                    return int(number)
            expected = "a number" if float in members else "a whole number"
            raise ValueError(f"Expected {expected}, got the text {value!r}. Send it as a number without quotes.")
        return value

    return BeforeValidator(coerce)


def _with_envelope_arguments(fn: Callable[..., Any]) -> inspect.Signature:
    """The signature of ``fn``, with :data:`EnvelopeArgument` on every parameter.

    Added last, so it runs before the other validators of the parameter.
    """
    hints = typing.get_type_hints(fn, include_extras=True)
    signature = inspect.signature(fn)
    parameters = [
        parameter.replace(
            annotation=Annotated[hints[parameter.name], scalar_argument(hints[parameter.name]), EnvelopeArgument]
        )
        for parameter in signature.parameters.values()
    ]
    return signature.replace(parameters=parameters, return_annotation=hints.get("return", signature.return_annotation))


def _decode_json_argument(value: Any) -> Any:
    """Unwrap a schema envelope, and explain a JSON string that does not parse.

    FastMCP decodes a JSON string argument before validation, but it leaves a
    string that does not parse as it is, and validation then says only "Input
    should be a valid dictionary".  That names the type but not the fault, so
    the model sends the same call again.  A string that opens with a bracket
    or a brace was meant to be JSON, so its syntax error and position are
    reported instead.  Any other string is left alone, so a real type error is
    still reported as one.
    """
    if not isinstance(value, str):
        return _unwrap_schema_envelope(value)
    stripped = value.strip()
    if not stripped.startswith(("[", "{")):
        return value
    try:
        decoded = json.loads(stripped)
    except ValueError as exc:
        raise ValueError(
            f"This argument was sent as a string holding JSON, and that JSON is "
            f"not valid: {exc}. Send the argument as a JSON value, not as a "
            f"string, or correct the syntax at the position named."
        ) from exc
    return _unwrap_schema_envelope(decoded)


#: Applied to every list- or object-typed tool argument.
JsonArgument = BeforeValidator(_decode_json_argument)

mcp = FastMCP(
    "DrugDiscovery",
    instructions=(
        "MCP server for de novo drug design powered by REINVENT4. "
        "Score molecules, discover scoring components and generative models, "
        "and run multi-property optimization campaigns."
    ),
)


def tool() -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a tool that runs in a worker thread.

    FastMCP calls synchronous tools on its event loop, so one long call
    (cofolding takes minutes) would hold up every other request, including
    the UI's job and results polling. The function itself stays synchronous.
    Every argument also accepts a schema envelope (see
    :func:`_unwrap_envelope_argument`).
    """

    register = mcp.tool()

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        async def run(*args: Any, **kwargs: Any) -> Any:
            return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))

        run.__signature__ = _with_envelope_arguments(fn)  # type: ignore[attr-defined]
        register(run)
        return fn

    return decorate


# ---------------------------------------------------------------------------
# Tool: list_scoring_components
# ---------------------------------------------------------------------------


@tool()
def list_scoring_components() -> str:
    """List all available native REINVENT4 scoring components.

    Returns component names, types (scorer/filter/penalty), and their
    parameter schemas. Use this to discover what components can be used
    in score_molecules or TTP definitions.

    Common components include: QED, MolecularWeight, HBondDonors,
    HBondAcceptors, SlogP, NumRotBond, TPSA, CustomAlerts, SAScore,
    TanimotoSimilarity, and many more.
    """

    from reinvent4_mcp.tools.discovery import list_scoring_components as _impl

    return json.dumps(_impl(), indent=2)


# ---------------------------------------------------------------------------
# Tool: list_available_models
# ---------------------------------------------------------------------------


@tool()
def list_available_models() -> str:
    """List all registered generative model priors and their availability.

    Returns model registry keys (e.g. '.reinvent', '.libinvent'),
    expected file paths, whether the prior file exists on disk, and
    model type descriptions. Use this to check which models are
    available before launching optimization or transfer learning.
    """

    from reinvent4_mcp.tools.discovery import list_available_models as _impl

    return json.dumps(_impl(), indent=2)


# ---------------------------------------------------------------------------
# Tool: list_transforms
# ---------------------------------------------------------------------------


@tool()
def list_transforms() -> str:
    """List all available score transform types and their parameters.

    Transforms map raw component scores to the 0-1 range for aggregation.
    Common transforms: sigmoid, reverse_sigmoid, double_sigmoid, step,
    right_step, left_step.
    """

    from reinvent4_mcp.tools.discovery import list_transforms as _impl

    return json.dumps(_impl(), indent=2)


# ---------------------------------------------------------------------------
# Tool: list_external_services
# ---------------------------------------------------------------------------


@tool()
def list_external_services() -> str:
    """Check health and capabilities of configured external services.

    For each enabled service (Boltz, PoseBusters, ADMET, RetroDMTA) sends a
    GET /health and reports the URL and status ('ok'/'unhealthy'/'unreachable').

    For the multi-endpoint predictors it also reports the selector the caller
    MUST supply so scoring does not silently fall back to a default:
      * admet     -> 'endpoints' (pick one via endpoint / predict_admet)
      * retrodmta -> 'targets'   (pick one via target / predict_retrodmta)

    Call this before authoring a TTP external objective or using
    predict_admet / predict_retrodmta so you use valid endpoint/target names.
    """

    from reinvent4_mcp.tools.external import list_external_services as _impl

    return json.dumps(_impl(), indent=2)


# ---------------------------------------------------------------------------
# Tool: predict_admet
# ---------------------------------------------------------------------------


@tool()
def predict_admet(
    smiles: Annotated[
        list[str],
        JsonArgument,
        Field(description="SMILES strings to predict ADMET properties for"),
    ],
    endpoints: Annotated[
        list[str] | None,
        JsonArgument,
        Field(
            default=None,
            description=(
                "Which ADMET endpoints to return (subset of the service's "
                "endpoint list, e.g. ['logp', 'caco2_permeability', "
                "'aqueous_solubility']). Omit to return all endpoints. Call "
                "list_external_services to see the valid endpoint names."
            ),
        ),
    ] = None,
) -> str:
    """Predict ADMET properties for molecules directly (out-of-band, not RL).

    Use this to answer property questions ("what is the permeability/logP/
    solubility of these molecules?"). Returns per-molecule mean/std for each
    requested endpoint plus the applicability-domain pass flag. For RL scoring,
    use a TTP external objective with service='admet' and
    service_params={'endpoint': '<name>'} instead.
    """

    from reinvent4_mcp.tools.external import predict_admet as _impl

    return json.dumps(_impl(smiles, endpoints), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: predict_retrodmta
# ---------------------------------------------------------------------------


@tool()
def predict_retrodmta(
    smiles: Annotated[
        list[str],
        JsonArgument,
        Field(description="SMILES strings to predict RetroDMTA endpoints for"),
    ],
    target: Annotated[
        str,
        Field(
            description=(
                "Project target to predict for (required), e.g. 'FXA'. Call "
                "list_external_services to see the valid target names."
            ),
        ),
    ],
    window: Annotated[
        str,
        Field(default="latest", description="Temporal window index or 'latest'"),
    ] = "latest",
    method: Annotated[
        str,
        Field(
            default="ensemble",
            description="Model: ensemble | xgboost | chemprop | chemeleon",
        ),
    ] = "ensemble",
) -> str:
    """Predict RetroDMTA project endpoints for a target directly (out-of-band).

    ``target`` is required; without it the service cannot know which model to
    use. Returns per-molecule per-endpoint mean/std for that target. For RL
    scoring, use a TTP external objective with service='retrodmta' and
    service_params={'target': '<name>'} instead.
    """

    from reinvent4_mcp.tools.external import predict_retrodmta as _impl

    return json.dumps(_impl(smiles, target, window, method), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: profile_interactions
# ---------------------------------------------------------------------------


@tool()
def profile_interactions(
    smiles: Annotated[
        list[str] | None,
        JsonArgument,
        Field(
            default=None,
            description=(
                "Ligand SMILES to profile. SMILES-only returns the medchem "
                "taxonomy (named functional-group / ring / scaffold fragments). "
                "Pair index-wise with structure_paths to also get interactions."
            ),
        ),
    ] = None,
    structure_paths: Annotated[
        list[str] | None,
        JsonArgument,
        Field(
            default=None,
            description=(
                "Protein-ligand structure files (PDB/mmCIF), resolved under the "
                "service shared dir. Yields typed interactions (H-bond, ionic, "
                "hydrophobic, pi-stacking, ...) with residues/atoms/geometry. "
                "Index-aligned with smiles when both are given."
            ),
        ),
    ] = None,
) -> str:
    """Profile medchem fragments and/or protein-ligand interactions (out-of-band).

    Use this when the user wants to understand what a ligand IS (fragments, from
    SMILES) or what it's DOING in a pocket (typed interactions, from a structure /
    cofold). Not the RL loop: to reward interactions during optimization, add a
    TTP external objective with service='interaction_profiler' and
    service_params={'interaction_type': 'hbond'} (chained after a structure
    producer like Boltz via depends_on).
    """

    from reinvent4_mcp.tools.external import profile_interactions as _impl

    return json.dumps(_impl(smiles, structure_paths), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: score_molecules
# ---------------------------------------------------------------------------


@tool()
def score_molecules(
    smiles: Annotated[
        list[str],
        JsonArgument,
        Field(description="List of SMILES strings to score"),
    ],
    components: Annotated[
        list[dict[str, Any] | str] | None,
        JsonArgument,
        Field(
            default=None,
            description=(
                "Scoring components to evaluate (direct mode). Each item may "
                "be a class-name string (e.g. 'QED') or a dict with 'type' "
                "(e.g. {'type': 'MolecularWeight'}). Optional dict keys: "
                "'name', 'weight' (float, default 1.0), 'transform' (dict with "
                "'type' and params), 'params' (dict of component-specific "
                "settings, use plain values -- per-endpoint wrapping is "
                "automatic, e.g. {'smiles': ['CCO'], 'radius': 3}). "
                "Omit when using ttp_id or ttp."
            ),
        ),
    ] = None,
    aggregation: Annotated[
        str,
        Field(
            default="geometric_mean",
            description=(
                "Aggregation method: 'geometric_mean' or 'arithmetic_mean'. "
                "Ignored in TTP mode (uses the TTP's aggregation setting)."
            ),
        ),
    ] = "geometric_mean",
    ttp_id: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "ID of a stored TTP to use for scoring. "
                "When external services (Boltz, PoseBusters) are healthy, "
                "all objectives are scored with pipeline artifact passing. "
                "Otherwise only native components are scored."
            ),
        ),
    ] = None,
    ttp: Annotated[
        dict[str, Any] | None,
        JsonArgument,
        Field(
            default=None,
            description=(
                "Inline TTP definition (dict). Alternative to ttp_id. " "Use create_ttp to validate and persist TTPs."
            ),
        ),
    ] = None,
) -> str:
    """Score a batch of molecules using REINVENT4 scoring components.

    Two modes:
    1. Direct: pass 'components' list (e.g. [{"type": "QED", "weight": 0.5}])
    2. TTP-based: pass 'ttp_id' (stored) or 'ttp' (inline TTP dict).
       When external services are healthy, all objectives (including Boltz
       affinity and PoseBusters pose quality) are scored with pipeline
       artifact passing. Otherwise only native components are scored.

    Returns per-molecule component breakdowns (raw + transformed),
    summary statistics, and scoring_mode ('full' or 'native_only').

    In TTP mode every external objective runs through the same
    ExternalRESTScorer class, so read 'mapper_summary.external_components'
    (and each 'summary.per_component[name].source') to see which service,
    URL and selector -- e.g. admet endpoint, boltz affinity_mode -- produced
    a given score.

    Example (direct mode):
    [
      {"type": "QED", "weight": 0.5},
      {"type": "MolecularWeight", "weight": 0.3,
       "transform": {"type": "double_sigmoid", "high": 500, "low": 200,
                      "coef_div": 500, "coef_si": 20, "coef_se": 20}}
    ]
    """

    from reinvent4_mcp.tools.scoring import score_molecules as _impl

    ttp_dict = _ensure_dict(ttp) if ttp is not None else None
    result = _impl(smiles, components, aggregation, ttp_id=ttp_id, ttp=ttp_dict)
    return json.dumps(result, indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: create_ttp
# ---------------------------------------------------------------------------


@tool()
def create_ttp(
    ttp: Annotated[
        dict[str, Any],
        JsonArgument,
        Field(
            description=(
                "Full TTP definition (JSON object). No extra fields allowed "
                "at any level -- unknown keys cause validation errors.\n"
                "\n"
                "Top-level fields:\n"
                "  id (str, required): lowercase slug, e.g. 'jak2-lead-opt'\n"
                "  name (str, required): human-readable name\n"
                "  scoring (object, required): see below\n"
                "  pre_scoring (object, optional): fast drug-likeness descriptors\n"
                "  target (object, optional): protein info for Boltz scoring\n"
                "  constraints (list, optional): structural filters\n"
                "\n"
                "IMPORTANT: 'name' must be unique across ALL pre_scoring\n"
                "components and scoring objectives combined.\n"
                "\n"
                "pre_scoring structure:\n"
                "  {components: [{name, component, weight?, transform?}, ...]}\n"
                "  'component' must be one of: QED, MolecularWeight, HBondDonors,\n"
                "  HBondAcceptors, SlogP, NumRotBond.\n"
                "\n"
                "target structure (what Boltz folds, plus context):\n"
                "  {protein_sequence?, structure_path?, structure_chain?,\n"
                "   pdb_id?, msa_path?, templates?, protein_pdb_path?}\n"
                "  Exactly one of 'protein_sequence' (amino acids, preferably the\n"
                "  construct or domain) and 'structure_path' (a .cif/.pdb on the\n"
                "  shared volume, whose chain 'structure_chain' is read for its\n"
                "  deposited construct). 'msa_path' is a .a3m matching that\n"
                "  sequence. 'templates' is [{path, chain_id, force?, threshold?}]\n"
                "  and biases the cofold towards cleaned single-chain files that\n"
                "  already exist. 'pdb_id' is provenance only; no service reads it.\n"
                "\n"
                "scoring structure:\n"
                "  {aggregation?: 'geometric_mean'|'arithmetic_mean',\n"
                "   objectives: [{name, type, component?, weight?, transform?,\n"
                "                 params?, ...}]}\n"
                "  'type' MUST be exactly 'native' or 'external'.\n"
                "  Native objectives require 'component' (REINVENT4 class name).\n"
                "  Native objectives may include 'params' (dict) for component-\n"
                "  specific settings (e.g. reference SMILES for TanimotoSimilarity).\n"
                "  External objectives require 'service' (e.g. 'boltz', 'admet')\n"
                "  and its selector in 'service_params'. For enabled known\n"
                "  services, do NOT set 'service_url': the server supplies the\n"
                "  configured URL. A custom service must give its 'service_url'.\n"
                "\n"
                "constraints structure (list of objects):\n"
                "  [{type: 'custom_alerts', smarts: ['[pattern]', ...]}, ...]\n"
                "\n"
                "transform structure (on any component/objective):\n"
                "  {type: 'sigmoid'|'reverse_sigmoid'|'double_sigmoid'|'step'|\n"
                "   'right_step'|'left_step'|'value_mapping'|'exponential_decay',\n"
                "   ...type-specific params (low, high, k, etc.)}\n"
            ),
        ),
    ],
) -> str:
    """Create and persist a new Therapeutic Target Profile (TTP).

    A TTP defines the full multi-property optimization objective:
    drug-likeness descriptors (pre-scoring), scoring objectives
    (native REINVENT4 components or external REST services), and
    structural constraints.

    Example TTP with QED and SA score objectives:

        {
          "id": "lead-opt-example",
          "name": "Lead Optimization (QED + SA)",
          "scoring": {
            "aggregation": "geometric_mean",
            "objectives": [
              {
                "name": "QED Score",
                "type": "native",
                "component": "QED",
                "weight": 1.0
              },
              {
                "name": "SA Score",
                "type": "native",
                "component": "SAScore",
                "weight": 0.8,
                "transform": {
                  "type": "reverse_sigmoid",
                  "low": 1.0, "high": 4.0, "k": 0.4
                }
              }
            ]
          }
        }

    Note: pre_scoring components and scoring objectives share the same
    name namespace -- every 'name' must be unique across both sections.

    Returns the created TTP with its version number, or an error if
    validation fails or the ID already exists.
    """

    from reinvent4_mcp.tools.ttp import create_ttp as _impl

    return json.dumps(_impl(_ensure_dict(ttp)), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: update_ttp
# ---------------------------------------------------------------------------


@tool()
def update_ttp(
    ttp_id: Annotated[
        str,
        Field(description="ID of the TTP to update"),
    ],
    updates: Annotated[
        dict[str, Any],
        JsonArgument,
        Field(
            description=(
                "Partial update to apply. Uses the same schema as "
                "create_ttp -- provide only the fields you want to change. "
                "Nested dicts are merged recursively. Version is "
                "auto-incremented. The same validation rules apply: "
                "no extra fields, type must be 'native' or 'external', "
                "constraints must be a list, etc."
            ),
        ),
    ],
) -> str:
    """Update an existing TTP with partial changes.

    Merges the updates into the current TTP, validates the result,
    and auto-increments the version. Both the updated current file
    and a versioned snapshot are saved.

    Example -- change an objective's weight and add a constraint:

        ttp_id: "jak2-lead-opt"
        updates: {
          "scoring": {
            "objectives": [
              {"name": "SA Score", "type": "native",
               "component": "SAScore", "weight": 0.5}
            ]
          },
          "constraints": [
            {"type": "custom_alerts", "smarts": ["[#7]=[#7]"]}
          ]
        }

    Tip: call get_ttp first to see the current structure.
    """

    from reinvent4_mcp.tools.ttp import update_ttp as _impl

    return json.dumps(_impl(ttp_id, _ensure_dict(updates)), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: get_ttp
# ---------------------------------------------------------------------------


@tool()
def get_ttp(
    ttp_id: Annotated[
        str,
        Field(description="ID of the TTP to retrieve"),
    ],
    version: Annotated[
        int | None,
        Field(
            default=None,
            description=("Specific version to retrieve. " "Omit to get the latest version."),
        ),
    ] = None,
) -> str:
    """Retrieve a stored TTP by ID, optionally at a specific version.

    Returns the full TTP definition including all objectives, weights,
    transforms, target info, and constraints. Use list_ttps to see
    available TTP IDs.
    """

    from reinvent4_mcp.tools.ttp import get_ttp as _impl

    return json.dumps(_impl(ttp_id, version), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: list_ttps
# ---------------------------------------------------------------------------


@tool()
def list_ttps() -> str:
    """List all stored TTPs with summary metadata.

    Returns ID, name, and current version for each TTP.
    Use get_ttp to retrieve the full definition.
    """

    from reinvent4_mcp.tools.ttp import list_ttps as _impl

    return json.dumps(_impl(), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: delete_ttp
# ---------------------------------------------------------------------------


@tool()
def delete_ttp(
    ttp_id: Annotated[
        str,
        Field(description="ID of the TTP to delete"),
    ],
) -> str:
    """Delete a stored TTP and all its version history.

    This is irreversible. The TTP and all versioned snapshots are removed.
    """

    from reinvent4_mcp.tools.ttp import delete_ttp as _impl

    return json.dumps(_impl(ttp_id), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: run_optimization
# ---------------------------------------------------------------------------


@tool()
def run_optimization(
    ttp_id: Annotated[
        str | None,
        Field(
            default=None,
            description="ID of a stored TTP to optimise against.",
        ),
    ] = None,
    ttp: Annotated[
        dict[str, Any] | None,
        JsonArgument,
        Field(
            default=None,
            description="Inline TTP definition (alternative to ttp_id).",
        ),
    ] = None,
    model: Annotated[
        str,
        Field(
            default=".reinvent",
            description=(
                "Prior model: registry key (e.g. '.reinvent') or file path. "
                "Use list_available_models to see options."
            ),
        ),
    ] = ".reinvent",
    max_steps: Annotated[
        int,
        Field(
            default=300,
            description="Maximum RL steps for this campaign.",
        ),
    ] = 300,
    batch_size: Annotated[
        int | None,
        Field(
            default=None,
            description=(
                "Molecules generated per RL step. Overrides process config. " "Lower values reduce Boltz cost per step."
            ),
        ),
    ] = None,
    sigma: Annotated[
        int | None,
        Field(default=None, description="DAP sigma (reward sharpness). Overrides process config."),
    ] = None,
    learning_rate: Annotated[
        float | None,
        Field(default=None, description="Optimizer learning rate. Overrides process config."),
    ] = None,
    resume_from: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Checkpoint path to resume from. Use the checkpoint_path "
                "returned by stop_optimization or get_optimization_status."
            ),
        ),
    ] = None,
    termination: Annotated[
        dict[str, Any] | None,
        JsonArgument,
        Field(
            default=None,
            description="Early termination criteria (e.g. convergence threshold).",
        ),
    ] = None,
    seed_smiles: Annotated[
        list[str] | None,
        JsonArgument,
        Field(
            default=None,
            description=(
                "List of SMILES strings used as input seeds for Mol2Mol "
                "priors, one SMILES per list item, copied exactly as given "
                "(never joined into one string). Required when model is a "
                "Mol2Mol variant (e.g. '.m2m_medium'). Ignored for "
                "Reinvent priors."
            ),
        ),
    ] = None,
) -> str:
    """Launch an RL optimization campaign using a TTP.

    Composes a Scorer from the TTP's full objective set (pre-scoring
    descriptors + native components + external REST services like Boltz
    affinity and PoseBusters pose validation), generates a REINVENT4
    config, and starts a background RL process.

    Monitor progress with get_optimization_status. Stop with
    stop_optimization. Resume from checkpoint by passing the
    checkpoint_path to resume_from.

    Workflow:
    1. run_optimization(ttp_id="jak2-lead", max_steps=300)
    2. get_optimization_status(job_id)  -- poll periodically
    3. stop_optimization(job_id)  -- if intervention needed
    4. update_ttp("jak2-lead", {...})  -- adjust weights/objectives
    5. run_optimization(ttp_id="jak2-lead", resume_from="<checkpoint>")
    """

    from reinvent4_mcp.tools.optimization import run_optimization as _impl

    ttp_dict = _ensure_dict(ttp) if ttp is not None else None
    result = _impl(
        ttp_id=ttp_id,
        ttp=ttp_dict,
        model=model,
        max_steps=max_steps,
        batch_size=batch_size,
        sigma=sigma,
        learning_rate=learning_rate,
        resume_from=resume_from,
        termination=termination,
        seed_smiles=seed_smiles,
    )
    return json.dumps(result, indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: get_optimization_status
# ---------------------------------------------------------------------------


@tool()
def get_optimization_status(
    job_id: Annotated[
        str,
        Field(description="ID of the optimization job to query."),
    ],
) -> str:
    """Monitor a running or completed optimization job with convergence diagnostics.

    Returns the current state, step count, score trajectory,
    per-component statistics, and automated convergence diagnostics
    with actionable warnings and recommendations.

    Key fields for agent decision-making:
    - trajectory.current_step / max_steps: progress
    - trajectory.mean_total_score: overall performance
    - trajectory.latest_mean_score: recent performance (plateau detection)
    - trajectory.per_component: per-component summary stats (mean/max/min)
    - trajectory.validity_rate: model health
    - trajectory.score_trajectory: step-by-step total score trend
    - trajectory.per_component_trajectory: step-by-step trend per component

    Convergence diagnostics (trajectory.diagnostics):
    - convergence_status: 'early' | 'improving' | 'plateau' | 'diverging' | 'stable' | 'completed'
    - plateau_detected: whether the score has stopped improving
    - diverging: whether scores are declining
    - improvement_rate: score change per step (recent window)
    - trend: early_mean, mid_mean, recent_mean, overall_improvement
    - component_health: per-component NaN rates and status ('healthy' | 'degraded' | 'failing')
    - warnings: list of actionable warnings (low_validity, score_plateau, component_failure, etc.)
    - recommendations: list of suggested actions for the agent

    Poll this every few minutes during a run. Use diagnostics.convergence_status
    and diagnostics.warnings to decide when to stop and adjust the TTP.
    """

    from reinvent4_mcp.tools.results import get_optimization_status as _impl

    return json.dumps(_impl(job_id), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: stop_optimization
# ---------------------------------------------------------------------------


@tool()
def stop_optimization(
    job_id: Annotated[
        str,
        Field(description="ID of the optimization job to stop."),
    ],
    force: Annotated[
        bool,
        Field(
            default=False,
            description=(
                "Override the stop guard. For a person who confirmed the stop in the UI; the agent does not set it. "
                "A job that has run less than 10 minutes, or that has not finished its first step and has run less "
                "than an hour, is refused without it."
            ),
        ),
    ] = False,
) -> str:
    """Stop a running optimization job and save a checkpoint.

    Sends a graceful interrupt to the REINVENT4 process, which saves
    a checkpoint file. The checkpoint can be used with run_optimization's
    resume_from parameter to continue the run after TTP adjustments.

    A job in its first 10 minutes, or one that has not finished a step in its
    first hour, is refused and must be left running. Results not being ready
    is never a reason to stop a job; check get_job_alerts for evidence of a
    stall first.

    Returns the checkpoint path and final status.
    """

    from reinvent4_mcp.tools.optimization import stop_optimization as _impl

    return json.dumps(_impl(job_id, force=force), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: run_transfer_learning
# ---------------------------------------------------------------------------


@tool()
def run_transfer_learning(
    model: Annotated[
        str,
        Field(
            default=".reinvent",
            description=(
                "Prior model to fine-tune: registry key (e.g. '.reinvent') "
                "or file path. Use list_available_models to see options."
            ),
        ),
    ] = ".reinvent",
    smiles: Annotated[
        list[str] | None,
        JsonArgument,
        Field(
            default=None,
            description=(
                "Inline list of SMILES strings for training. " "Provide either this or smiles_file, not both."
            ),
        ),
    ] = None,
    smiles_file: Annotated[
        str | None,
        Field(
            default=None,
            description=(
                "Path to a .smi file with training SMILES (one per line). " "Provide either this or smiles, not both."
            ),
        ),
    ] = None,
    num_epochs: Annotated[
        int,
        Field(default=50, description="Number of training epochs."),
    ] = 50,
    batch_size: Annotated[
        int,
        Field(default=128, description="Training batch size."),
    ] = 128,
    save_every_n_epochs: Annotated[
        int,
        Field(default=5, description="Save a checkpoint every N epochs."),
    ] = 5,
    sample_batch_size: Annotated[
        int,
        Field(
            default=2000,
            description="Molecules sampled for validation metrics.",
        ),
    ] = 2000,
    validation_smiles: Annotated[
        list[str] | None,
        JsonArgument,
        Field(
            default=None,
            description="Inline list of SMILES for validation (optional).",
        ),
    ] = None,
    validation_smiles_file: Annotated[
        str | None,
        Field(
            default=None,
            description="Path to a validation .smi file (optional).",
        ),
    ] = None,
    standardize_smiles: Annotated[
        bool,
        Field(default=True, description="Standardize SMILES before training."),
    ] = True,
    randomize_smiles: Annotated[
        bool,
        Field(default=True, description="Randomize SMILES representations."),
    ] = True,
    output_model_file: Annotated[
        str,
        Field(
            default="tl_model.model",
            description="Base name for the output model file.",
        ),
    ] = "tl_model.model",
) -> str:
    """Fine-tune a generative model on a SMILES dataset via transfer learning.

    Transfer learning adapts a prior model to produce molecules similar
    to the provided SMILES set. The resulting model can then be used as
    the starting agent for run_optimization (RL).

    Workflow:
    1. run_transfer_learning(model=".reinvent", smiles=[...], num_epochs=50)
    2. get_optimization_status(job_id)  -- monitor TL progress
    3. Use the output model in run_optimization(model="<output_model_path>")

    Epoch-level checkpoints are saved as <output_model_file>.<epoch>.chkpt
    in the job working directory. Choose the best epoch based on
    validation NLL (lower is better).
    """

    from reinvent4_mcp.tools.optimization import run_transfer_learning as _impl

    result = _impl(
        model=model,
        smiles=smiles,
        smiles_file=smiles_file,
        num_epochs=num_epochs,
        batch_size=batch_size,
        save_every_n_epochs=save_every_n_epochs,
        sample_batch_size=sample_batch_size,
        validation_smiles=validation_smiles,
        validation_smiles_file=validation_smiles_file,
        standardize_smiles=standardize_smiles,
        randomize_smiles=randomize_smiles,
        output_model_file=output_model_file,
    )
    return json.dumps(result, indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: get_top_candidates
# ---------------------------------------------------------------------------


@tool()
def get_top_candidates(
    job_id: Annotated[
        str | None,
        Field(
            default=None,
            description="ID of an optimization job to extract candidates from.",
        ),
    ] = None,
    csv_path: Annotated[
        str | None,
        Field(
            default=None,
            description="Direct path to a REINVENT4 output CSV (alternative to job_id).",
        ),
    ] = None,
    top_n: Annotated[
        int,
        Field(default=50, description="Number of top candidates to return."),
    ] = 50,
    min_score: Annotated[
        float | None,
        Field(default=None, description="Minimum total score threshold."),
    ] = None,
) -> str:
    """Extract the best molecules from an optimization run.

    Reads the output CSV, filters for valid molecules above the
    minimum score, deduplicates by SMILES, and returns the top-N
    ranked by total score with per-component breakdowns.

    Use after a run completes or during a run to peek at intermediate
    results.

    A run that has not produced its first batch yet returns
    ``{"status": "not_ready", "state": "running", ...}`` rather than
    candidates. That is a normal stage of every run, not a fault: poll
    get_optimization_status until the state is ``completed`` and read the
    results then. Do NOT stop the job because results are not ready.
    """

    from reinvent4_mcp.tools.results import get_top_candidates as _impl

    return json.dumps(
        _impl(job_id=job_id, csv_path=csv_path, top_n=top_n, min_score=min_score),
        indent=2,
        default=_json_default,
    )


# ---------------------------------------------------------------------------
# Tool: read_results
# ---------------------------------------------------------------------------


@tool()
def read_results(
    csv_path: Annotated[
        str,
        Field(description="Path to a REINVENT4 output CSV file."),
    ],
) -> str:
    """Parse a REINVENT4 output CSV and return summary statistics.

    Provides n_rows, unique SMILES count, validity rate,
    total score statistics, and per-component averages.
    Useful for analysing results from any REINVENT4 run without
    a tracked job ID.
    """

    from reinvent4_mcp.tools.results import read_results as _impl

    return json.dumps(_impl(csv_path), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: get_job_alerts
# ---------------------------------------------------------------------------


@tool()
def get_job_alerts() -> str:
    """Check all running jobs for problems that may need intervention.

    Returns alerts for: job failures, scoring service errors,
    score plateaus, divergence, component failures, validity drops,
    and stalled progress. Each alert includes severity and a
    recommended action.

    Call this periodically during long optimization runs.
    """

    from reinvent4_mcp.jobs.manager import get_job_manager

    return json.dumps(get_job_manager().get_alerts(), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: list_jobs
# ---------------------------------------------------------------------------


@tool()
def list_jobs() -> str:
    """List all tracked optimization jobs with their current status.

    Returns job IDs, states (queued/running/completed/failed/stopped),
    TTP IDs, and creation times. Use get_optimization_status for
    detailed metrics on a specific job.
    """

    from reinvent4_mcp.jobs.manager import get_job_manager

    manager = get_job_manager()
    return json.dumps(manager.list_jobs(), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: list_shared_assets
# ---------------------------------------------------------------------------


@tool()
def list_shared_assets() -> str:
    """List usable files on the shared volume (structures, MSAs, cofold outputs).

    Use this to GROUND any path before profiling or cofolding -- never guess or
    invent a file path. Returns categorized, /shared-relative paths:
    - ``structures``: protein/complex PDB/mmCIF files (feed to
      ``profile_interactions`` structure_paths).
    - ``msas``: precomputed alignments (.a3m/.fasta/...) usable as a TTP
      target ``msa_path``.
    - ``cofold_outputs``: structures produced by Boltz (under ``predictions/``).
    Returns an empty (non-error) result when nothing is present.
    """

    from reinvent4_mcp.tools.external import list_shared_assets as _impl

    return json.dumps(_impl(), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: prepare_structure
# ---------------------------------------------------------------------------


@tool()
def prepare_structure(
    pdb_id: Annotated[
        str | None,
        Field(
            description=(
                "PDB entry to fetch onto the shared volume (e.g. '4ZC9'); " "already-fetched entries are reused."
            ),
        ),
    ] = None,
    path: Annotated[
        str | None,
        Field(
            description=(
                "A structure already on the shared volume, instead of pdb_id; "
                "the /shared-relative path from list_shared_assets."
            ),
        ),
    ] = None,
    chain: Annotated[
        str | None,
        Field(
            description=(
                "Author chain id to report in full and to build the template "
                "from; needed when the file holds several proteins."
            ),
        ),
    ] = None,
    template: Annotated[
        bool,
        Field(
            description=("Also write the cleaned single-chain mmCIF to use as a " "Boltz-2 template."),
        ),
    ] = False,
) -> str:
    """Put a structure to work: fetch a PDB entry, read its chains, make a template.

    This is the only way to get a file onto the shared volume, so use it instead
    of asking the user to upload one. Three steps, in this order:
    1. ``pdb_id`` downloads the entry's mmCIF (or ``path`` names one already
       there) and reports every protein ``chains`` entry with its length.
    2. ``chain`` returns that chain's sequence. Set TTP ``target.structure_path``
       to the returned path and ``target.structure_chain`` to the chain to fold
       exactly what the file holds, instead of pasting ``protein_sequence``.
    3. ``template`` writes the cleaned single-chain mmCIF Boltz-2 templates
       against and returns a ready ``target.templates`` entry; add
       ``force``/``threshold`` to hold the cofold near it.
    Returns an error, never a guess, when the entry or the chain does not exist.
    """

    from reinvent4_mcp.tools.structures import prepare_structure as _impl

    return json.dumps(_impl(pdb_id=pdb_id, path=path, chain=chain, template=template), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: read_molecules
# ---------------------------------------------------------------------------


@tool()
def read_molecules(
    path: Annotated[
        str,
        Field(
            description=(
                "A .smi, .smiles, .csv, .sdf or .mol file on the shared " "volume, as a /shared-relative path."
            ),
        ),
    ],
    limit: Annotated[
        int,
        Field(
            default=2000,
            description="Most molecules to return; the file's total is reported either way.",
        ),
    ] = 2000,
) -> str:
    """Read the molecules of a file on the shared volume as SMILES.

    Use it when the user points at a file of compounds -- a series to optimise,
    a set to score -- instead of asking them to paste the SMILES. A CSV is read
    from its SMILES column, an SD file through RDKit. Returns ``smiles`` (ready
    for ``seed_smiles``, ``score_molecules`` or ``predict_admet``), the file's
    ``count``, and how many records were ``unreadable``.
    """

    from reinvent4_mcp.tools.structures import read_molecules as _impl

    return json.dumps(_impl(path, limit), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: fetch_target_info
# ---------------------------------------------------------------------------


@tool()
def fetch_target_info(
    query: Annotated[
        str,
        Field(
            description=(
                "A UniProt accession (e.g. 'O60885' for BRD4) or free text "
                "such as a gene name plus organism (e.g. 'BRD4 mouse'). Free "
                "text finds the human protein unless another organism is named."
            ),
        ),
    ],
    pdb_ids: Annotated[
        list[str] | None,
        JsonArgument,
        Field(
            description=("PDB entries whose crystallised construct to report; by " "default the top-ranked entries."),
        ),
    ] = None,
) -> str:
    """Look up a protein target on UniProt (sequence, PDB constructs, function).

    Use this whenever a target is named but no sequence is provided, instead of
    recalling a sequence from memory. The search is for the human protein
    unless the query names another organism. Returns the primary accession, protein/
    gene names, organism, the FULL-LENGTH canonical sequence
    (``sequence_kind: "full_length"``), a short function summary, PDB entries
    ranked best first with the UniProt range each covers, and ``constructs``:
    the crystallised sequence of the top entries. Cofold a construct (or a
    domain range) by default, not the full-length sequence, which is many times
    slower; use full length only when the user asks for it. On network failure
    it returns an error and does NOT fabricate a sequence.
    """

    from reinvent4_mcp.tools.uniprot import fetch_target_info as _impl

    return json.dumps(_impl(query, pdb_ids), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Tool: fetch_compound
# ---------------------------------------------------------------------------


@tool()
def fetch_compound(
    name: Annotated[
        str,
        Field(
            description=(
                "Compound name or synonym to resolve to a real SMILES via "
                "PubChem (e.g. 'JQ1', 'aspirin', 'acetazolamide', 'imatinib')."
            ),
        ),
    ],
) -> str:
    """Resolve a molecule NAME to a real SMILES from PubChem.

    Use this whenever a molecule is referred to by name instead of a SMILES.
    NEVER recall a SMILES from memory - hallucinated SMILES are frequently
    invalid (RDKit cannot parse or 3D-embed them) and break cofolding. Returns
    the isomeric ``smiles`` (use it directly for score_molecules /
    profile_interactions), plus CID, formula, and IUPAC name. On failure it
    returns an error and does not fabricate a structure - ask the user to paste
    the SMILES.
    """

    from reinvent4_mcp.tools.pubchem import fetch_compound as _impl

    return json.dumps(_impl(name), indent=2, default=_json_default)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ensure_dict(value: Any) -> dict[str, Any]:
    """Coerce a JSON string to a dict if needed.

    LLMs sometimes pass tool arguments as JSON strings instead of
    parsed dicts.  This handles that gracefully instead of failing
    with a Pydantic validation error.
    """
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, TypeError):
            pass
    raise TypeError(f"Expected a JSON object (dict), got {type(value).__name__}")


def _json_default(obj: Any) -> Any:
    """Handle non-standard types for JSON serialization."""
    import numpy as np

    if isinstance(obj, (np.floating, float)):
        if np.isnan(obj):
            return None
        return float(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, set):
        return list(obj)
    return repr(obj)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        stream=sys.stderr,
    )


def main() -> None:
    """Launch the Drug Discovery MCP server with stdio transport."""

    config = get_config()
    configure_logging(config.logging.level)

    logger.info(f"Starting Drug Discovery MCP server v{__version__}")

    try:
        ensure_reinvent4_importable()
        logger.info("REINVENT4 is importable")
    except RuntimeError as exc:
        logger.warning(f"REINVENT4 not found at startup: {exc}")

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
