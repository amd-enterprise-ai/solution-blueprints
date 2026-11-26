// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { ChainDraft, MoleculeType, MsaMode } from "../types";

const PLACEHOLDERS: Record<MoleculeType, string> = {
  protein: "Paste amino acid sequence...",
  rna: "Paste RNA nucleotide sequence...",
  dna: "Paste DNA nucleotide sequence...",
  ligand: "Enter SMILES string...",
  ligand_ccd: "Enter CCD code(s), comma-separated (e.g. ATP or ATP,MG)...",
};

const LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";

function labelFor(chain: ChainDraft, index: number): string {
  const letter = LETTERS[index] || String(index + 1);
  if (chain.moleculeType === "rna" || chain.moleculeType === "dna") {
    return `${chain.moleculeType.toUpperCase()} ${letter}`;
  }
  if (chain.moleculeType === "ligand" || chain.moleculeType === "ligand_ccd") {
    return `Ligand ${letter}`;
  }
  return `Protein ${letter}`;
}

type Props = {
  chains: ChainDraft[];
  msaMode: MsaMode;
  onChange: (chains: ChainDraft[]) => void;
};

function MsaFileButton({
  fileName,
  onPick,
  onClear,
}: {
  fileName: string;
  onPick: (file: File | null) => void;
  onClear: () => void;
}) {
  return (
    <div className="msa-upload">
      <label
        className="msa-upload-btn"
      >
        Attach MSA (optional)
        <input
          type="file"
          accept=".a3m,.npz"
          onChange={(event) => {
            const file = event.target.files?.[0] ?? null;
            onPick(file);
            event.target.value = "";
          }}
        />
      </label>
      <span
        className="msa-format-info"
        tabIndex={0}
        aria-label="Supported MSA formats: .a3m and .npz"
      >
        ?
        <span className="msa-format-tooltip" role="tooltip">
          Supported formats: .a3m, .npz
        </span>
      </span>
      {fileName ? (
        <>
          <span className="msa-filename">{fileName}</span>
          <button className="btn-icon" type="button" onClick={onClear} aria-label={`Remove ${fileName}`}>
            ×
          </button>
        </>
      ) : null}
    </div>
  );
}

function emptyChain(): ChainDraft {
  return {
    id: Date.now(),
    moleculeType: "protein",
    copies: 1,
    text: "",
    file: null,
    fileName: "",
  };
}

export function ChainEditor({ chains, msaMode, onChange }: Props) {
  function update(id: number, patch: Partial<ChainDraft>) {
    onChange(chains.map((chain) => (chain.id === id ? { ...chain, ...patch } : chain)));
  }

  function setMoleculeType(chain: ChainDraft, moleculeType: MoleculeType) {
    const patch: Partial<ChainDraft> = { moleculeType };
    if (moleculeType !== "protein" && moleculeType !== "rna") {
      patch.file = null;
      patch.fileName = "";
    }
    update(chain.id, patch);
  }

  return (
    <div>
      <label className="field-label">Chains</label>
      {chains.map((chain, index) => {
        const showMsa = msaMode === "none" && (chain.moleculeType === "protein" || chain.moleculeType === "rna");
        return (
          <div className="chain-row" key={chain.id}>
            <div className="chain-row-header">
              <div className="chain-label">{labelFor(chain, index)}</div>
              <div className="chain-controls">
                <label className="control-group">
                  <span>Entity</span>
                  <select
                    className="type-select"
                    value={chain.moleculeType}
                    onChange={(event) => setMoleculeType(chain, event.target.value as MoleculeType)}
                  >
                    <option value="protein">Protein</option>
                    <option value="rna">RNA</option>
                    <option value="dna">DNA</option>
                    <option value="ligand">Ligand (SMILES)</option>
                    <option value="ligand_ccd">Ligand (CCD)</option>
                  </select>
                </label>
                <label className="control-group">
                  <span>Copies</span>
                  <input
                    className="copies-input"
                    type="number"
                    min={1}
                    value={chain.copies}
                    onChange={(event) => update(chain.id, { copies: Number(event.target.value) })}
                  />
                </label>
                <button
                  className="btn-icon"
                  type="button"
                  onClick={() => onChange(chains.filter((item) => item.id !== chain.id))}
                  aria-label={`Remove chain ${LETTERS[index] || index + 1}`}
                  title={`Remove chain ${LETTERS[index] || index + 1}`}
                >
                  ×
                </button>
              </div>
            </div>
            <textarea
              value={chain.text}
              placeholder={PLACEHOLDERS[chain.moleculeType]}
              onChange={(event) => update(chain.id, { text: event.target.value })}
            />
            {showMsa ? (
              <MsaFileButton
                fileName={chain.fileName}
                onPick={(file) => update(chain.id, { file, fileName: file?.name ?? "" })}
                onClear={() => update(chain.id, { file: null, fileName: "" })}
              />
            ) : null}
          </div>
        );
      })}
      <button
        className="btn-add"
        type="button"
        onClick={() =>
          onChange([
            ...chains,
            emptyChain(),
          ])
        }
      >
        + Add Chain
      </button>
    </div>
  );
}
