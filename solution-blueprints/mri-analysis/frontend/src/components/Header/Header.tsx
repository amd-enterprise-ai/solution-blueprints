// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import amdLogo from "../../assets/AMD_E_Wh_RGB.png";
import { SUBTITLE, TITLE } from "../../defaults";
import type { HealthStatus } from "../../types/api";
import styles from "./Header.module.css";

interface HeaderProps {
  health: HealthStatus | null;
}

export function Header({ health }: HeaderProps) {
  const state = health === null ? "pending" : health.status === "ok" ? "ok" : "down";
  const text =
    health === null
      ? "Checking LLM..."
      : health.status === "ok"
        ? `LLM ready — ${health.model}`
        : "LLM unavailable";

  return (
    <header className={styles.header}>
      {/* Same max-width and padding as <main>, so the title lines up with the panel below. */}
      <div className={styles.inner}>
        <div className={styles.brand}>
          <div className={styles.logoWrap}>
            <img className={styles.logo} src={amdLogo} alt="AMD" />
            <span className={styles.logoCaption}>Solution Blueprint</span>
          </div>
          <span className={styles.divider} aria-hidden="true" />
          <div className={styles.titles}>
            {/* Split per character to animate; aria-label keeps it one word for screen readers. */}
            <h1 className={styles.title} aria-label={TITLE}>
              {Array.from(TITLE).map((char, i) => (
                <span
                  key={i}
                  className={styles.char}
                  style={{ animationDelay: `${i * 45}ms` }}
                  aria-hidden="true"
                >
                  {char === " " ? " " : char}
                </span>
              ))}
            </h1>
            <p className={styles.subtitle}>{SUBTITLE}</p>
          </div>
        </div>

        {/* The state class tints the whole pill; the dot follows via currentColor. */}
        <span className={`${styles.status} ${styles[state]}`} role="status" aria-live="polite">
          <span className={styles.dot} aria-hidden="true" />
          {text}
        </span>
      </div>
    </header>
  );
}
