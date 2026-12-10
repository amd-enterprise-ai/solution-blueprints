# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The interaction profiler reads mmCIF structures.

The fixture is the 4MW ligand of RCSB entry 4ZC9 with the 14 protein residues
within 4.5 Å of it, in the mmCIF that "Fetch from RCSB" stores.
"""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

import pytest

pytest.importorskip("MDAnalysis")
pytest.importorskip("openmm")
pytest.importorskip("interaction_profiler")

from interaction_profiler import core  # noqa: E402
from interaction_profiler.core import profile_molecule  # noqa: E402
from interaction_profiler.io import MoleculeInput, load_structure  # noqa: E402
from interaction_profiler.prep.receptor import ReceptorPrep  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "4zc9_pocket.cif"


@pytest.mark.parametrize("suffix", [".cif", ".mmcif", ".pdbx", ".cif.gz"])
def test_load_structure_reads_mmcif(tmp_path, suffix):
    src = tmp_path / f"4ZC9{suffix}"
    if suffix.endswith(".gz"):
        with FIXTURE.open("rb") as raw, gzip.open(src, "wb") as out:
            shutil.copyfileobj(raw, out)
    else:
        shutil.copy(FIXTURE, src)

    struct = load_structure(src)

    assert struct.path == str(src)
    # The author chain IDs and residue numbers, as in the PDB file of the entry.
    assert [(s.resname, s.chain) for s in struct.detect_ligands()] == [("4MW", "A")]
    assert 4000 in set(struct.u.residues.resids)


def test_long_ids_load_unchanged(tmp_path):
    """mmCIF holds IDs that PDB format cannot: a residue number of five digits
    and a residue name of more than three characters."""
    src = tmp_path / "long_ids.cif"
    src.write_text(_rewrite_ligand_column(FIXTURE.read_text(), {16: "12345", 17: "4MW12"}))

    struct = load_structure(src)

    assert [(s.resname, s.resnum) for s in struct.detect_ligands()] == [("4MW12", 12345)]


def test_an_unsupported_format_is_refused(tmp_path):
    src = tmp_path / "model.xyz"
    src.write_text("1\ncomment\nC 0.0 0.0 0.0\n")

    with pytest.raises(ValueError, match="unsupported structure format '.xyz'"):
        load_structure(src)


def test_malformed_mmcif_gives_a_clear_error(tmp_path):
    src = tmp_path / "broken.cif"
    src.write_text("data_broken\n_cell.length_a 10.0\n")

    with pytest.raises(ValueError) as exc:
        load_structure(src)

    assert "could not parse structure 'broken.cif' as .cif" in str(exc.value)


def test_mmcif_without_group_pdb_names_the_missing_column(tmp_path):
    """A writer can leave out group_PDB; MDAnalysis then refuses the file."""
    text = FIXTURE.read_text().splitlines()
    header = next(i for i, line in enumerate(text) if line.startswith("_atom_site.group_PDB"))
    rows = [
        " ".join(line.split()[1:]) if line.startswith(("ATOM", "HETATM")) else line
        for i, line in enumerate(text)
        if i != header
    ]
    src = tmp_path / "no_group.cif"
    src.write_text("\n".join(rows) + "\n")

    with pytest.raises(ValueError, match="must have a group_PDB column"):
        load_structure(src)


def test_profile_molecule_on_mmcif(tmp_path):
    src = tmp_path / "4ZC9.cif"
    shutil.copy(FIXTURE, src)

    result = profile_molecule(MoleculeInput(name="4zc9", structure=str(src)))

    assert result.error is None, result.error
    assert result.metadata.receptor == "protein"
    assert result.interactions


def test_receptor_preparation_gives_the_ligand_back(tmp_path):
    """PDBFixer reading an mmCIF puts the ligand under its label chain ID, so
    the profiler must still find it in the prepared structure."""
    import MDAnalysis as mda

    src = tmp_path / "4ZC9.cif"
    shutil.copy(FIXTURE, src)
    struct = load_structure(src)
    (sel,) = struct.detect_ligands()

    prep = core.prepare_receptor(str(src))
    universe = mda.Universe(prep.prepared_path)

    assert core._find_ligand(universe, sel, None).n_atoms > 0


def test_profiling_works_when_receptor_preparation_writes_nothing(tmp_path, monkeypatch):
    """The fallback is the input file, which MDAnalysis must be able to read."""
    src = tmp_path / "4ZC9.cif"
    shutil.copy(FIXTURE, src)
    monkeypatch.setattr(core, "prepare_receptor", lambda path, **kw: ReceptorPrep(warnings=["no output"]))

    result = profile_molecule(MoleculeInput(name="4zc9", structure=str(src)))

    assert result.error is None, result.error
    assert result.interactions


def test_peptide_profiling_works_on_mmcif(tmp_path, monkeypatch):
    src = tmp_path / "4ZC9.cif"
    shutil.copy(FIXTURE, src)
    monkeypatch.setattr(core, "prepare_receptor", lambda path, **kw: ReceptorPrep(warnings=["no output"]))

    result = profile_molecule(MoleculeInput(name="4zc9", structure=str(src), peptide_ligand_chain="A"))

    assert result.error is None, result.error


def _rewrite_ligand_column(text: str, columns: dict[int, str]) -> str:
    """Set ``_atom_site`` columns of the ligand rows."""
    out = []
    for line in text.splitlines():
        if line.startswith(("ATOM", "HETATM")):
            fields = line.split()
            if fields[5] == "4MW" or fields[17] == "4MW":
                for column, value in columns.items():
                    fields[column] = value
                line = " ".join(fields)
        out.append(line)
    return "\n".join(out) + "\n"
