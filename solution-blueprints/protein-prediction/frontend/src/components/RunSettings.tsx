// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState } from "react";

type Props = {
  seed: string;
  numDiffusionSamples: string;
  maxDiffusionSamples: number;
  onSeed: (value: string) => void;
  onSamples: (value: string) => void;
};

export function RunSettings({ seed, numDiffusionSamples, maxDiffusionSamples, onSeed, onSamples }: Props) {
  const [open, setOpen] = useState(false);

  return (
    <div className="config">
      <button
        className="config-toggle"
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <span className="config-toggle-main">
          <span className="config-title">Configuration</span>
        </span>
        <span className="config-chevron" aria-hidden="true">
          {open ? "▾" : "▸"}
        </span>
      </button>
      {open ? (
        <div className="config-panel">
          <label className="config-field">
            <span>Seed</span>
            <input inputMode="numeric" value={seed} onChange={(event) => onSeed(event.target.value)} />
          </label>
          <label className="config-field">
            <span>Diffusion samples</span>
            <input
              inputMode="numeric"
              value={numDiffusionSamples}
              onChange={(event) => onSamples(event.target.value)}
            />
          </label>
          <p className="msa-hint">
            Each sample is another candidate structure for this seed. Choose 1 to {maxDiffusionSamples}.
          </p>
        </div>
      ) : null}
    </div>
  );
}
