# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Turn the browser's chain form into an OpenFold3 /predict body."""

import os
import string

MAX_CHAINS = 26
# Local-run fallbacks. A deployment sets these from values.yaml via the UI pod env.
_FALLBACK_SEED = 101001
_FALLBACK_DIFFUSION_SAMPLES = 1
_FALLBACK_MAX_DIFFUSION_SAMPLES = 20
_LETTERS = string.ascii_uppercase
_SEQUENCE_TYPES = ("protein", "rna", "dna")
_TAGS = {"protein": "P", "rna": "R", "dna": "D", "ligand": "L"}


def assign_chain_ids(chains_input: list[dict]) -> list[dict]:
    """Expand copy counts into chain IDs A–Z and strip sequence whitespace."""
    index = 0
    chains: list[dict] = []
    for entry in chains_input:
        copies = int(entry.get("copies") or 1)
        if copies < 1:
            raise ValueError("copies must be at least 1")
        if index + copies > MAX_CHAINS:
            raise ValueError(f"Total chain count exceeds {MAX_CHAINS} (A-Z)")
        chain_ids = list(_LETTERS[index : index + copies])
        index += copies
        molecule_type = entry.get("molecule_type") or "protein"
        if molecule_type in ("ligand", "ligand_ccd"):
            chain: dict = {"molecule_type": "ligand", "chain_ids": chain_ids}
            if molecule_type == "ligand":
                smiles = str(entry.get("smiles") or "").strip()
                if not smiles:
                    raise ValueError("Ligand chain missing SMILES string")
                chain["smiles"] = smiles
            else:
                ccd = str(entry.get("ccd") or "").strip()
                if not ccd:
                    raise ValueError("Ligand chain missing CCD code")
                chain["ccd_codes"] = [code.strip().upper() for code in ccd.split(",") if code.strip()]
                if not chain["ccd_codes"]:
                    raise ValueError("Ligand chain missing CCD code")
        elif molecule_type in _SEQUENCE_TYPES:
            sequence = "".join(str(entry.get("sequence") or "").split())
            if not sequence:
                raise ValueError(f"{molecule_type} chain missing sequence")
            chain = {"molecule_type": molecule_type, "chain_ids": chain_ids, "sequence": sequence}
        else:
            raise ValueError(f"Unknown molecule type: {molecule_type}")
        chains.append(chain)
    if not chains:
        raise ValueError("No chains provided")
    return chains


def chain_summary(chains: list[dict]) -> str:
    parts = []
    for chain in chains:
        value = chain.get("sequence") or chain.get("smiles") or ",".join(chain.get("ccd_codes") or [])
        tag = _TAGS.get(chain["molecule_type"], "?")
        parts.append(f"[{tag}] {value[:20]}...(x{len(chain['chain_ids'])})")
    return " | ".join(parts)


def prediction_config() -> dict[str, int]:
    """Seed and diffusion-sample limits from the deployment environment."""
    maximum = _env_int("MAX_DIFFUSION_SAMPLES", _FALLBACK_MAX_DIFFUSION_SAMPLES, minimum=1)
    samples = _env_int("DEFAULT_DIFFUSION_SAMPLES", _FALLBACK_DIFFUSION_SAMPLES, minimum=1, maximum=maximum)
    seed = _env_int("DEFAULT_SEED", _FALLBACK_SEED, minimum=0)
    return {"seed": seed, "num_diffusion_samples": samples, "max_diffusion_samples": maximum}


def run_settings(seed: object = None, num_diffusion_samples: object = None) -> tuple[int, int]:
    """Parse the Configuration fields. Missing values keep the deployment defaults."""
    config = prediction_config()
    parsed_seed = config["seed"] if _blank(seed) else _whole_number(seed, "Seed", minimum=0)
    parsed_samples = (
        config["num_diffusion_samples"]
        if _blank(num_diffusion_samples)
        else _whole_number(
            num_diffusion_samples,
            "Diffusion samples",
            minimum=1,
            maximum=config["max_diffusion_samples"],
        )
    )
    return parsed_seed, parsed_samples


def predict_body(chains: list[dict], *, use_msa_server: bool, seed: int, num_diffusion_samples: int) -> dict:
    """Body for the AIM ``data`` field. Templates stay off for every MSA mode."""
    return {
        "queries": {"user_query": {"chains": chains}},
        "seeds": [seed],
        "num_diffusion_samples": num_diffusion_samples,
        "use_msa_server": use_msa_server,
        "use_templates": False,
        "output_format": "mmcif",
    }


def _env_int(name: str, fallback: int, *, minimum: int, maximum: int | None = None) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        number = fallback
    else:
        number = _whole_number(raw, name, minimum=minimum, maximum=maximum)
    if number < minimum or (maximum is not None and number > maximum):
        limit = f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
        raise ValueError(f"{name} must be {limit}")
    return number


def _blank(value: object) -> bool:
    return value is None or str(value).strip() == ""


def _whole_number(value: object, label: str, *, minimum: int, maximum: int | None = None) -> int:
    text = str(value).strip()
    if text.startswith("-"):
        digits = text[1:]
        negative = True
    else:
        digits = text
        negative = False
    if not digits.isdigit():
        raise ValueError(f"{label} must be a whole number")
    number = -int(digits) if negative else int(digits)
    if number < minimum or (maximum is not None and number > maximum):
        limit = f"between {minimum} and {maximum}" if maximum is not None else f"at least {minimum}"
        raise ValueError(f"{label} must be {limit}")
    return number
