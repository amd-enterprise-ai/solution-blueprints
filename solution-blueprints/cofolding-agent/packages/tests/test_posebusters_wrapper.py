# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for the PoseBusters FastAPI wrapper service.

Covers:
- Boltz2 PDB-to-SDF ligand extraction
- DataFrame scoring: fraction-of-checks-passed computation
- Per-check metadata: boolean arrays aligned with SMILES
- Mode selection and validation
- Failure handling (empty DataFrame, exceptions, missing files)
- FastAPI endpoint validation (400s) and success path
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

_HAS_RDKIT = importlib.util.find_spec("rdkit") is not None

_pb_spec = importlib.util.spec_from_file_location(
    "posebusters_app",
    str(Path(__file__).resolve().parents[2] / "services" / "posebusters" / "app.py"),
)
pb_app = importlib.util.module_from_spec(_pb_spec)
sys.modules["posebusters_app"] = pb_app
_pb_spec.loader.exec_module(pb_app)

MODES_REQUIRING_PROTEIN = pb_app.MODES_REQUIRING_PROTEIN
MODES_REQUIRING_REFERENCE = pb_app.MODES_REQUIRING_REFERENCE
VALID_MODES = pb_app.VALID_MODES
_boltz_pdb_to_sdf = pb_app._boltz_pdb_to_sdf
_score_single_molecule = pb_app._score_single_molecule
score_molecules = pb_app.score_molecules

client = TestClient(pb_app.app)


@pytest.fixture(autouse=True)
def _filesystem_root_is_shared(monkeypatch):
    """Most tests use fake absolute paths; let them all count as shared."""
    monkeypatch.setattr(pb_app, "SHARED_DIR", Path("/"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_bust_df(checks: dict[str, bool]) -> pd.DataFrame:
    """Create a single-row DataFrame mimicking PoseBusters output."""
    return pd.DataFrame([checks])


def _make_mock_buster(bust_return: pd.DataFrame) -> MagicMock:
    buster = MagicMock()
    buster.bust.return_value = bust_return
    return buster


# ---------------------------------------------------------------------------
# TestBoltzPdbToSdf
# ---------------------------------------------------------------------------

SAMPLE_COMPLEX_PDB = """\
ATOM      1  N   ALA A   1       1.000   2.000   3.000  1.00  0.00           N
ATOM      2  CA  ALA A   1       2.000   3.000   4.000  1.00  0.00           C
HETATM    3  C1  LIG B   1       5.000   6.000   7.000  1.00  0.00           C
HETATM    4  O1  LIG B   1       5.500   6.500   7.500  1.00  0.00           O
CONECT    3    4
CONECT    4    3
END
"""

SAMPLE_PDB_NO_LIGAND = """\
ATOM      1  N   ALA A   1       1.000   2.000   3.000  1.00  0.00           N
ATOM      2  CA  ALA A   1       2.000   3.000   4.000  1.00  0.00           C
END
"""

SAMPLE_PDB_NO_CONECT = """\
HETATM    1  C1  LIG B   1       5.000   6.000   7.000  1.00  0.00           C
HETATM    2  O1  LIG B   1       5.500   6.500   7.500  1.00  0.00           O
END
"""


@pytest.mark.skipif(not _HAS_RDKIT, reason="RDKit is not installed")
class TestBoltzPdbToSdf:
    """Unit tests for _boltz_pdb_to_sdf ligand extraction.

    These exercise the real RDKit-backed PDB-to-SDF conversion and are skipped
    in environments where RDKit is not installed.
    """

    def test_extracts_ligand_to_sdf(self, tmp_path):
        pdb_file = tmp_path / "complex.pdb"
        pdb_file.write_text(SAMPLE_COMPLEX_PDB)

        sdf_path = _boltz_pdb_to_sdf(pdb_file)

        assert sdf_path.exists()
        assert sdf_path.suffix == ".sdf"
        assert sdf_path.name == "complex_lig.sdf"
        content = sdf_path.read_text()
        assert "$$$$" in content  # SDF terminator

    def test_raises_on_no_matching_hetatm(self, tmp_path):
        pdb_file = tmp_path / "protein_only.pdb"
        pdb_file.write_text(SAMPLE_PDB_NO_LIGAND)

        with pytest.raises(ValueError, match="No HETATM records"):
            _boltz_pdb_to_sdf(pdb_file)

    def test_works_without_conect_records(self, tmp_path):
        """RDKit infers bonds from 3D coordinates when CONECT records are absent."""
        pdb_file = tmp_path / "no_conect.pdb"
        pdb_file.write_text(SAMPLE_PDB_NO_CONECT)

        sdf_path = _boltz_pdb_to_sdf(pdb_file)

        assert sdf_path.exists()
        assert sdf_path.read_text().strip().endswith("$$$$")

    def test_custom_resname(self, tmp_path):
        custom_pdb = """\
HETATM    1  C1  ATP B   1       5.000   6.000   7.000  1.00  0.00           C
END
"""
        pdb_file = tmp_path / "custom.pdb"
        pdb_file.write_text(custom_pdb)

        with pytest.raises(ValueError, match="No HETATM records"):
            _boltz_pdb_to_sdf(pdb_file, resname="LIG")

        sdf_path = _boltz_pdb_to_sdf(pdb_file, resname="ATP")
        assert sdf_path.exists()


# ---------------------------------------------------------------------------
# TestScoreSingleMolecule
# ---------------------------------------------------------------------------


class TestScoreSingleMolecule:
    """Unit tests for _score_single_molecule with mock PoseBusters."""

    def test_all_checks_pass(self):
        df = _make_bust_df(
            {
                "bond_lengths": True,
                "bond_angles": True,
                "internal_steric_clash": True,
                "sanitization": True,
            }
        )
        buster = _make_mock_buster(df)

        score, checks = _score_single_molecule(
            buster,
            Path("/fake/mol.pdb"),
            None,
            None,
        )

        assert score == pytest.approx(1.0)
        assert checks["bond_lengths"] is True
        assert checks["n_checks_passed"] == 4
        assert checks["n_checks_total"] == 4

    def test_partial_checks_pass(self):
        df = _make_bust_df(
            {
                "bond_lengths": True,
                "bond_angles": True,
                "internal_steric_clash": False,
                "sanitization": True,
            }
        )
        buster = _make_mock_buster(df)

        score, checks = _score_single_molecule(
            buster,
            Path("/fake/mol.pdb"),
            None,
            None,
        )

        assert score == pytest.approx(3 / 4)
        assert checks["internal_steric_clash"] is False
        assert checks["n_checks_passed"] == 3
        assert checks["n_checks_total"] == 4

    def test_empty_dataframe_returns_none(self):
        buster = _make_mock_buster(pd.DataFrame())

        score, checks = _score_single_molecule(
            buster,
            Path("/fake/mol.pdb"),
            None,
            None,
        )

        assert score is None
        assert checks == {}

    def test_exception_returns_none(self):
        buster = MagicMock()
        buster.bust.side_effect = RuntimeError("RDKit parse failure")

        score, checks = _score_single_molecule(
            buster,
            Path("/fake/corrupt.pdb"),
            None,
            None,
        )

        assert score is None
        assert checks == {}

    def test_passes_mol_cond_and_mol_true(self):
        df = _make_bust_df({"bond_lengths": True})
        buster = _make_mock_buster(df)

        _score_single_molecule(
            buster,
            Path("/fake/mol.pdb"),
            mol_cond=Path("/fake/protein.pdb"),
            mol_true=Path("/fake/ref.pdb"),
        )

        call_kwargs = buster.bust.call_args.kwargs
        assert call_kwargs["mol_cond"] == Path("/fake/protein.pdb")
        assert call_kwargs["mol_true"] == [Path("/fake/ref.pdb")]

    def test_no_bool_columns_returns_none(self):
        """DataFrame with only non-bool columns → no checks to evaluate."""
        df = pd.DataFrame([{"text_col": "value", "num_col": 42}])
        buster = _make_mock_buster(df)

        score, checks = _score_single_molecule(
            buster,
            Path("/fake/mol.pdb"),
            None,
            None,
        )

        assert score is None
        assert checks["n_checks_passed"] == 0
        assert checks["n_checks_total"] == 0


# ---------------------------------------------------------------------------
# TestScoreMolecules
# ---------------------------------------------------------------------------


class TestScoreMolecules:
    """Multi-molecule scoring with metadata pivoting."""

    @pytest.fixture(autouse=True)
    def _mock_pb_lib(self):
        """Inject a mock ``posebusters`` package into sys.modules."""
        self.mock_pb_cls = MagicMock()
        mock_module = MagicMock()
        mock_module.PoseBusters = self.mock_pb_cls
        with patch.dict(sys.modules, {"posebusters": mock_module}):
            yield

    @pytest.fixture(autouse=True)
    def _files_exist(self):
        """The test paths are fake; the service skips structures it cannot find."""
        with patch.object(Path, "exists", return_value=True):
            yield

    @pytest.fixture(autouse=True)
    def _mock_extraction(self):
        """Bypass ligand extraction — return the input path unchanged."""
        with patch("posebusters_app._boltz_pdb_to_sdf", side_effect=lambda p, **kw: p) as mock:
            self.mock_extract = mock
            yield

    def test_scores_multiple_molecules(self):
        df1 = _make_bust_df({"bond_lengths": True, "sanitization": True})
        df2 = _make_bust_df({"bond_lengths": True, "sanitization": False})

        mock_buster = MagicMock()
        mock_buster.bust.side_effect = [df1, df2]
        self.mock_pb_cls.return_value = mock_buster

        scores, metadata = score_molecules(
            smiles=["CCO", "c1ccccc1"],
            params={
                "mode": "dock",
                "protein_pdb_path": "/fake/protein.pdb",
                "structure_paths": ["/fake/mol_0.pdb", "/fake/mol_1.pdb"],
            },
        )

        assert len(scores) == 2
        assert scores[0] == pytest.approx(1.0)
        assert scores[1] == pytest.approx(0.5)

    def test_metadata_aligned_with_smiles(self):
        df1 = _make_bust_df({"bond_lengths": True, "clash": False})
        df2 = _make_bust_df({"bond_lengths": False, "clash": True})

        mock_buster = MagicMock()
        mock_buster.bust.side_effect = [df1, df2]
        self.mock_pb_cls.return_value = mock_buster

        _, metadata = score_molecules(
            smiles=["A", "B"],
            params={
                "mode": "mol",
                "structure_paths": ["/a.pdb", "/b.pdb"],
            },
        )

        assert metadata["bond_lengths"] == [True, False]
        assert metadata["clash"] == [False, True]
        assert metadata["n_checks_passed"] == [1, 1]
        assert metadata["n_checks_total"] == [2, 2]

    def test_partial_failure(self):
        df_ok = _make_bust_df({"bond_lengths": True})

        mock_buster = MagicMock()
        mock_buster.bust.side_effect = [df_ok, pd.DataFrame()]
        self.mock_pb_cls.return_value = mock_buster

        scores, metadata = score_molecules(
            smiles=["A", "B"],
            params={
                "mode": "mol",
                "structure_paths": ["/a.pdb", "/b.pdb"],
            },
        )

        assert scores[0] == pytest.approx(1.0)
        assert scores[1] is None

    def test_reference_paths_forwarded(self):
        df = _make_bust_df({"bond_lengths": True})
        mock_buster = MagicMock()
        mock_buster.bust.return_value = df
        self.mock_pb_cls.return_value = mock_buster

        score_molecules(
            smiles=["CCO"],
            params={
                "mode": "redock",
                "protein_pdb_path": "/protein.pdb",
                "structure_paths": ["/mol.pdb"],
                "reference_paths": ["/ref.pdb"],
            },
        )

        call_kwargs = mock_buster.bust.call_args.kwargs
        assert call_kwargs["mol_true"] == [Path("/ref.pdb")]

    def test_extraction_failure_skips_molecule(self):
        """When _boltz_pdb_to_sdf raises, the molecule is skipped with None score."""
        self.mock_extract.side_effect = ValueError("No HETATM records")

        df = _make_bust_df({"bond_lengths": True})
        mock_buster = MagicMock()
        mock_buster.bust.return_value = df
        self.mock_pb_cls.return_value = mock_buster

        scores, metadata = score_molecules(
            smiles=["CCO"],
            params={
                "mode": "mol",
                "structure_paths": ["/mol.pdb"],
            },
        )

        assert scores == [None]
        mock_buster.bust.assert_not_called()


# ---------------------------------------------------------------------------
# TestHealthEndpoint
# ---------------------------------------------------------------------------


class TestHealthEndpoint:

    def test_health_returns_ok(self):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# TestScoreEndpointValidation
# ---------------------------------------------------------------------------


class TestScoreEndpointValidation:
    """Request validation returning 400 errors."""

    def test_invalid_mode(self):
        resp = client.post(
            "/score",
            json={
                "smiles": ["CCO"],
                "params": {
                    "mode": "invalid_mode",
                    "structure_paths": ["/mol.pdb"],
                },
            },
        )
        assert resp.status_code == 400
        assert "Invalid mode" in resp.json()["detail"]

    def test_dock_mode_requires_protein_pdb(self):
        resp = client.post(
            "/score",
            json={
                "smiles": ["CCO"],
                "params": {
                    "mode": "dock",
                    "structure_paths": ["/mol.pdb"],
                    "protein_pdb_path": None,
                },
            },
        )
        assert resp.status_code == 400
        assert "protein_pdb_path" in resp.json()["detail"]

    def test_redock_mode_requires_reference_paths(self):
        resp = client.post(
            "/score",
            json={
                "smiles": ["CCO"],
                "params": {
                    "mode": "redock",
                    "protein_pdb_path": "/protein.pdb",
                    "structure_paths": ["/mol.pdb"],
                },
            },
        )
        assert resp.status_code == 400
        assert "reference_paths" in resp.json()["detail"]

    def test_smiles_structure_paths_length_mismatch(self):
        resp = client.post(
            "/score",
            json={
                "smiles": ["CCO", "c1ccccc1"],
                "params": {
                    "mode": "mol",
                    "structure_paths": ["/mol.pdb"],
                },
            },
        )
        assert resp.status_code == 400
        assert "Length mismatch" in resp.json()["detail"]

    def test_reference_paths_length_mismatch(self):
        resp = client.post(
            "/score",
            json={
                "smiles": ["CCO", "c1ccccc1"],
                "params": {
                    "mode": "redock",
                    "protein_pdb_path": "/protein.pdb",
                    "structure_paths": ["/m0.pdb", "/m1.pdb"],
                    "reference_paths": ["/r0.pdb"],
                },
            },
        )
        assert resp.status_code == 400
        assert "Length mismatch" in resp.json()["detail"]

    def test_mol_mode_does_not_require_protein(self):
        """mol mode skips protein requirement -- should not 400 on missing protein."""
        with patch("posebusters_app.score_molecules", return_value=([], {})):
            resp = client.post(
                "/score",
                json={
                    "smiles": [],
                    "params": {
                        "mode": "mol",
                        "structure_paths": [],
                    },
                },
            )
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# TestScoreEndpointSuccess
# ---------------------------------------------------------------------------


class TestScoreEndpointSuccess:
    """Successful /score requests with mocked PoseBusters."""

    @patch("posebusters_app.score_molecules")
    def test_returns_scores_and_metadata(self, mock_score):
        mock_score.return_value = (
            [0.85, 0.60],
            {
                "bond_lengths": [True, True],
                "sanitization": [True, False],
                "n_checks_passed": [2, 1],
                "n_checks_total": [2, 2],
            },
        )

        resp = client.post(
            "/score",
            json={
                "smiles": ["CCO", "c1ccccc1"],
                "params": {
                    "mode": "dock",
                    "protein_pdb_path": "/protein.pdb",
                    "structure_paths": ["/m0.pdb", "/m1.pdb"],
                },
            },
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["scores"] == [pytest.approx(0.85), pytest.approx(0.60)]
        assert data["metadata"]["bond_lengths"] == [True, True]
        assert data["metadata"]["n_checks_passed"] == [2, 1]

    @patch("posebusters_app.score_molecules")
    def test_internal_error_returns_500(self, mock_score):
        mock_score.side_effect = RuntimeError("Unexpected crash")

        resp = client.post(
            "/score",
            json={
                "smiles": ["CCO"],
                "params": {
                    "mode": "dock",
                    "protein_pdb_path": "/protein.pdb",
                    "structure_paths": ["/mol.pdb"],
                },
            },
        )

        assert resp.status_code == 500

    @patch("posebusters_app.score_molecules")
    def test_null_scores_for_failed_molecules(self, mock_score):
        mock_score.return_value = (
            [0.85, None],
            {
                "bond_lengths": [True, None],
                "n_checks_passed": [1, None],
                "n_checks_total": [1, None],
            },
        )

        resp = client.post(
            "/score",
            json={
                "smiles": ["CCO", "BAD"],
                "params": {
                    "mode": "dock",
                    "protein_pdb_path": "/protein.pdb",
                    "structure_paths": ["/m0.pdb", "/m1.pdb"],
                },
            },
        )

        data = resp.json()
        assert data["scores"][0] == pytest.approx(0.85)
        assert data["scores"][1] is None


# ---------------------------------------------------------------------------
# TestModeConstants
# ---------------------------------------------------------------------------


class TestModeConstants:
    """Verify mode constant sets are consistent."""

    def test_all_protein_modes_are_valid(self):
        assert MODES_REQUIRING_PROTEIN.issubset(VALID_MODES)

    def test_all_reference_modes_are_valid(self):
        assert MODES_REQUIRING_REFERENCE.issubset(VALID_MODES)

    def test_reference_modes_subset_of_protein_modes(self):
        assert MODES_REQUIRING_REFERENCE.issubset(MODES_REQUIRING_PROTEIN)


# ---------------------------------------------------------------------------
# TestSharedPathConfinement
# ---------------------------------------------------------------------------


class TestSharedPathConfinement:
    """Request paths must stay inside the shared directory."""

    @pytest.fixture(autouse=True)
    def _shared_dir(self, tmp_path, monkeypatch):
        self.shared = tmp_path / "shared"
        self.shared.mkdir()
        monkeypatch.setattr(pb_app, "SHARED_DIR", self.shared)

    def _post(self, **params):
        body = {"mode": "mol", "structure_paths": ["mol.pdb"], **params}
        return client.post("/score", json={"smiles": ["CCO"], "params": body})

    @patch("posebusters_app.score_molecules")
    def test_absolute_path_outside_shared_dir_rejected(self, mock_score):
        resp = self._post(structure_paths=["/etc/passwd"])

        assert resp.status_code == 400
        assert "escapes the shared directory" in resp.json()["detail"]
        mock_score.assert_not_called()

    @patch("posebusters_app.score_molecules")
    def test_parent_traversal_rejected(self, mock_score):
        resp = self._post(structure_paths=["../../etc/passwd"])

        assert resp.status_code == 400
        mock_score.assert_not_called()

    @patch("posebusters_app.score_molecules")
    def test_protein_and_reference_paths_checked(self, mock_score):
        protein = self._post(mode="dock", protein_pdb_path="/etc/hosts")
        reference = self._post(
            mode="redock",
            protein_pdb_path="protein.pdb",
            reference_paths=[str(self.shared / ".." / "ref.pdb")],
        )

        assert protein.status_code == 400
        assert "protein_pdb_path" in protein.json()["detail"]
        assert reference.status_code == 400
        assert "reference_paths" in reference.json()["detail"]
        mock_score.assert_not_called()

    @patch("posebusters_app.score_molecules")
    def test_paths_inside_shared_dir_accepted(self, mock_score):
        mock_score.return_value = ([1.0], {})

        resp = self._post(
            mode="dock",
            protein_pdb_path=str(self.shared / "protein.pdb"),
            structure_paths=["runs/mol.pdb"],
        )

        assert resp.status_code == 200
        mock_score.assert_called_once()

    def test_relative_path_resolves_under_shared_dir(self):
        resolved = pb_app._resolve_shared_path("runs/mol.pdb", "structure_paths entry")

        assert resolved == (self.shared / "runs" / "mol.pdb").resolve()

    def test_score_molecules_confines_paths_itself(self):
        with patch.dict(sys.modules, {"posebusters": MagicMock()}):
            with pytest.raises(pb_app.HTTPException) as exc_info:
                score_molecules(smiles=["CCO"], params={"mode": "mol", "structure_paths": ["/etc/passwd"]})

        assert exc_info.value.status_code == 400

    @patch("posebusters_app.score_molecules")
    def test_symlink_inside_shared_dir_pointing_outside_rejected(self, mock_score, tmp_path):
        outside = tmp_path / "outside"
        outside.mkdir()
        (self.shared / "link").symlink_to(outside, target_is_directory=True)

        resp = self._post(structure_paths=["link/mol.pdb"])

        assert resp.status_code == 400
        mock_score.assert_not_called()

    @patch("posebusters_app.score_molecules")
    def test_sibling_dir_with_shared_name_prefix_rejected(self, mock_score):
        sibling = self.shared.parent / (self.shared.name + "-other")
        sibling.mkdir()

        resp = self._post(structure_paths=[str(sibling / "mol.pdb")])

        assert resp.status_code == 400
        mock_score.assert_not_called()

    @patch("posebusters_app.score_molecules")
    def test_symlinked_shared_dir_accepts_paths_inside_it(self, mock_score, tmp_path, monkeypatch):
        mock_score.return_value = ([1.0], {})
        link = tmp_path / "shared-link"
        link.symlink_to(self.shared, target_is_directory=True)
        monkeypatch.setattr(pb_app, "SHARED_DIR", link)

        resp = self._post(structure_paths=[str(link / "mol.pdb")])

        assert resp.status_code == 200

    @patch("posebusters_app.score_molecules")
    def test_null_byte_in_path_rejected(self, mock_score):
        resp = self._post(structure_paths=["mol\u0000.pdb"])

        assert resp.status_code == 400
        mock_score.assert_not_called()

    @pytest.mark.parametrize(
        "params",
        [
            {"mode": "dock", "protein_pdb_path": "/etc/hosts", "structure_paths": ["mol.pdb"]},
            {
                "mode": "redock",
                "protein_pdb_path": "protein.pdb",
                "structure_paths": ["mol.pdb"],
                "reference_paths": ["../ref.pdb"],
            },
        ],
        ids=["protein", "reference"],
    )
    def test_score_molecules_confines_protein_and_reference_paths(self, params):
        (self.shared / "mol.pdb").write_text("")
        with (
            patch.dict(sys.modules, {"posebusters": MagicMock()}),
            patch.object(pb_app, "_boltz_pdb_to_sdf", side_effect=lambda path: path),
            patch.object(pb_app, "_score_single_molecule", return_value=(1.0, {})),
        ):
            with pytest.raises(pb_app.HTTPException) as exc_info:
                score_molecules(smiles=["CCO"], params=params)

        assert exc_info.value.status_code == 400
