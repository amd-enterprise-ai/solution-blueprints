// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState } from "react";
import type { PendingImage } from "@/helpers/image";
import styles from "./Composer.module.css";

interface ComposerProps {
  image: PendingImage | null;
  error: string | null;
  onSend: (text: string) => void;
  onAttach: () => void;
  onClearImage: () => void;
  onToggleMenu: () => void;
}

export function Composer({ image, error, onSend, onAttach, onClearImage, onToggleMenu }: ComposerProps) {
  const [draft, setDraft] = useState("");

  const ready = Boolean(draft.trim() || image);

  const submit = () => {
    if (!ready) return;
    onSend(draft.trim());
    setDraft("");
  };

  return (
    <div className={styles.composer}>
      {error && <p className={styles.error}>{error}</p>}

      {image && (
        <div className={styles.preview}>
          <img src={image.dataUri} alt='' />
          <span className={styles.name}>{image.name}</span>
          <button type='button' className={styles.clear} onClick={onClearImage} aria-label='Remove image'>
            ×
          </button>
        </div>
      )}

      <div className={styles.row}>
        <button type='button' className={styles.menuBtn} onClick={onToggleMenu} data-menu-button aria-label='Menu'>
          <svg width='17' height='12' viewBox='0 0 17 12' fill='none'>
            <path
              d='M0.834961 5.83502H15.835M0.834961 0.835022H15.835M0.834961 10.835H15.835'
              stroke='currentColor'
              strokeWidth='1.67'
              strokeLinecap='round'
              strokeLinejoin='round'
            />
          </svg>
        </button>

        <input
          className={styles.input}
          value={draft}
          placeholder='Ask, or describe what you want…'
          autoComplete='off'
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              submit();
            }
          }}
        />

        <button type='button' className={styles.clip} onClick={onAttach} aria-label='Attach an image'>
          <svg width='15' height='15' viewBox='0 0 24 24' fill='none' stroke='currentColor' strokeWidth='1.6'>
            <path d='M21.4 11.05 12.25 20.2a6 6 0 0 1-8.49-8.49l9.2-9.19a4 4 0 0 1 5.65 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48' />
          </svg>
        </button>

        <button
          type='button'
          className={`${styles.send} ${ready ? styles.sendReady : ""}`}
          onClick={submit}
          disabled={!ready}
          aria-label='Send'
        >
          <svg width='18' height='16' viewBox='0 0 18 16' fill='none' xmlns='http://www.w3.org/2000/svg'>
            <path
              d='M7.62804 7.9741H3.04471M2.97416 8.21702L1.02839 14.0293C0.875533 14.4859 0.799102 14.7142 0.853953 14.8548C0.901585 14.9769 1.00389 15.0695 1.13012 15.1047C1.27549 15.1453 1.49504 15.0465 1.93415 14.8489L15.8604 8.58205C16.289 8.38918 16.5033 8.29274 16.5695 8.15878C16.6271 8.04239 16.6271 7.90582 16.5695 7.78943C16.5033 7.65546 16.289 7.55903 15.8604 7.36616L1.9293 1.09721C1.49151 0.900203 1.27262 0.801701 1.1274 0.842108C1.00128 0.8772 0.89899 0.969521 0.851192 1.09139C0.796155 1.23172 0.871769 1.45953 1.023 1.91516L2.9747 7.79538C3.00068 7.87363 3.01366 7.91276 3.01879 7.95278C3.02334 7.98829 3.02329 8.02424 3.01865 8.05973C3.01342 8.09974 3.00034 8.13883 2.97416 8.21702Z'
              stroke='currentColor'
              strokeWidth='1.66667'
              strokeLinecap='round'
              strokeLinejoin='round'
            />
          </svg>
        </button>
      </div>
    </div>
  );
}
