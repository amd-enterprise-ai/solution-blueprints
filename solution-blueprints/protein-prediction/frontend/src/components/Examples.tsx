// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from "react";
import { EXAMPLES, type ExampleChain } from "../examples";
import type { MoleculeType } from "../types";

type Props = {
  onApply: (chains: ExampleChain[]) => void;
};

const CHAIN_LABEL: Record<MoleculeType, string> = {
  protein: "Protein",
  rna: "RNA",
  dna: "DNA",
  ligand: "Ligand",
  ligand_ccd: "Ligand",
};

function PreviewIcon() {
  return (
    <svg className="example-hint-icon" viewBox="0 0 16 16" aria-hidden="true">
      <path
        fill="none"
        stroke="currentColor"
        strokeWidth="1.4"
        d="M1.5 8s2.5-4.5 6.5-4.5S14.5 8 14.5 8s-2.5 4.5-6.5 4.5S1.5 8 1.5 8z"
      />
      <circle cx="8" cy="8" r="2" fill="none" stroke="currentColor" strokeWidth="1.4" />
    </svg>
  );
}

export function Examples({ onApply }: Props) {
  const [open, setOpen] = useState(true);
  const [hintId, setHintId] = useState<string | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!hintId) {
      return;
    }
    function onPointerDown(event: PointerEvent) {
      if (!panelRef.current?.contains(event.target as Node)) {
        setHintId(null);
      }
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setHintId(null);
      }
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [hintId]);

  return (
    <div className="config">
      <button
        className="config-toggle"
        type="button"
        aria-expanded={open}
        onClick={() => {
          setOpen((current) => !current);
          setHintId(null);
        }}
      >
        <span className="config-toggle-main">
          <span className="config-title">Examples</span>
        </span>
        <span className="config-chevron" aria-hidden="true">
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open ? (
        <div className="config-panel" ref={panelRef}>
          {EXAMPLES.map((example) => {
            const shown = hintId === example.id;
            const hintDomId = `example-sequences-${example.id}`;
            return (
              <div className="example-row" key={example.id}>
                <div className="example-choice">
                  <button
                    className="btn-add example-apply"
                    type="button"
                    onClick={() => {
                      onApply(example.chains);
                      setHintId(null);
                    }}
                  >
                    {example.label}
                  </button>
                  <button
                    className={shown ? "example-hint example-hint-open" : "example-hint"}
                    type="button"
                    aria-expanded={shown}
                    aria-controls={hintDomId}
                    aria-label={`Show sequences for ${example.label}`}
                    onClick={() => setHintId(shown ? null : example.id)}
                  >
                    <PreviewIcon />
                  </button>
                </div>
                {shown ? (
                  <div className="example-popover" id={hintDomId} role="region" aria-label={`${example.label} sequences`}>
                    {example.chains.map((chain) => (
                      <div className="example-chain" key={`${example.id}-${chain.chainId}`}>
                        <div className="example-chain-label">
                          {CHAIN_LABEL[chain.moleculeType]} {chain.chainId}
                        </div>
                        <pre className="example-sequence">{chain.sequence}</pre>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
