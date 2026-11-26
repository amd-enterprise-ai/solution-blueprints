// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import styles from "./Header.module.css";
import amdLogoBlack from "../../assets/AMD_E_Blk_RGB.png";
import amdLogoWhite from "../../assets/AMD_E_Wh_RGB.png";
import type { SystemHealthState, PollState } from "../../hooks/useSystemHealth";
import { useTheme } from "../../hooks/useTheme";

// Fallback until /sys/health returns the title set from the chart's com.amd.aim.title annotation.
const DEFAULT_TITLE = "Clinical Diagnostic Assistant";

interface HeaderProps {
  health: SystemHealthState;
}

const SERVICES: { key: keyof Omit<SystemHealthState, "overall">; label: string }[] = [
  { key: "ner", label: "NER" },
  { key: "embedding", label: "Embeddings" },
  { key: "llm", label: "LLM" },
  { key: "neo4j", label: "Graph" },
  { key: "orchestrator", label: "Pipeline" },
];

function statusLabel(overall: SystemHealthState["overall"]): string {
  if (overall === "ok") return "System ready";
  if (overall === "degraded") return "Degraded";
  return "Connecting…";
}

export function Header({ health }: HeaderProps) {
  const { theme, toggleTheme } = useTheme();

  return (
    <header className={styles.header}>
      <div className={styles.brand}>
        <div className={styles.brandLockup}>
          <img className={styles.brandLogo} src={theme === "dark" ? amdLogoWhite : amdLogoBlack} alt="AMD" />
          <span>SOLUTION BLUEPRINTS</span>
        </div>
        <div className={styles.brandCopy}>
          <strong>{health.title ?? DEFAULT_TITLE}</strong>
          <span>Analyze SOAP notes to extract clinical entities and generate differential diagnoses.</span>
        </div>
      </div>

      <div className={styles.right}>
        {SERVICES.filter(({ key }) => key !== "neo4j" || health.neo4j !== "disabled").map(({ key, label }) => {
          const status = health[key] as PollState;
          return (
            <span key={key} className={styles.pill}>
              <span className={`${styles.dot} ${styles[status]}`} />
              {label}
            </span>
          );
        })}
        <span className={`${styles.statusBadge} ${styles[health.overall]}`}>
          <span className={`${styles.dot} ${styles[health.overall]}`} />
          {statusLabel(health.overall)}
        </span>
        <button
          className={styles.themeToggle}
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
        >
          {theme === "dark" ? (
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">
              <circle cx="8" cy="8" r="3.5" stroke="currentColor" strokeWidth="1.4" />
              <path
                d="M8 1V2.5M8 13.5V15M15 8H13.5M2.5 8H1M12.95 3.05L11.9 4.1M4.1 11.9L3.05 12.95M12.95 12.95L11.9 11.9M4.1 4.1L3.05 3.05"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
              />
            </svg>
          ) : (
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" xmlns="http://www.w3.org/2000/svg">
              <path
                d="M14 9.29A6.3 6.3 0 0 1 6.71 2 6.3 6.3 0 1 0 14 9.29Z"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinejoin="round"
              />
            </svg>
          )}
        </button>
      </div>
    </header>
  );
}
