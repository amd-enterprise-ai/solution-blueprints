// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect } from "react";
import styles from "./AboutModal.module.css";

interface AboutModalProps {
  open: boolean;
  onClose: () => void;
}

const STEPS: { key: string; title: string; body: string; gpu?: boolean }[] = [
  {
    key: "replay",
    title: "Replay",
    body: "A card transaction is read from the IEEE-CIS dataset every 750 ms, so the feed runs at a speed you can actually read.",
  },
  {
    key: "rules",
    title: "Rules engine",
    body: "Deterministic rules run first. A hard-block rule, such as a duplicate transaction ID, declines immediately and skips both models.",
  },
  {
    key: "gnn",
    title: "Graph network",
    body: "A 3-layer GraphSAGE links transactions that share a card or identity key, then compresses that neighbourhood into 64 numbers.",
    gpu: true,
  },
  {
    key: "xgb",
    title: "XGBoost",
    body: "Combines 453 features of the transaction itself with the graph embedding, and returns one fraud probability.",
    gpu: true,
  },
  {
    key: "decision",
    title: "Decision",
    body: "The probability is compared against your thresholds: approve, send to review, or block. A rule hit can push an approval up to review.",
  },
];

const ACTIONS: { title: string; body: string }[] = [
  {
    title: "Run the feed",
    body: "Start and pause the stream from the header. Each row is a real transaction scored end to end, with the time it took.",
  },
  {
    title: "Move the thresholds",
    body: "Drag the review and block handles. Every transaction already on screen is re-judged instantly, so you can see what a stricter or looser policy would have caught.",
  },
  {
    title: "Ask why",
    body: "Click any row to open it. You get the transaction, the score, and the plain-English rules that fired on it.",
  },
];

export function AboutModal({ open, onClose }: AboutModalProps) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className={styles.overlay}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className={styles.box} role='dialog' aria-modal='true' aria-label='About this blueprint'>
        <button type='button' className={styles.close} onClick={onClose} aria-label='Close'>
          ✕
        </button>

        <header className={styles.head}>
          <p className={styles.eyebrow}>AMD Solution Blueprint</p>
          <h2 className={styles.title}>Catching card fraud as it happens</h2>
          <p className={styles.lede}>
            Every transaction is scored by three things working together — a rules engine, a graph
            neural network, and a gradient-boosted classifier. This screen shows that happening one
            transaction at a time, and lets you change where the line is drawn.
          </p>
        </header>

        <section className={styles.section}>
          <h3 className={styles.sectionTitle}>What happens to each transaction</h3>
          <ol className={styles.steps}>
            {STEPS.map((s, i) => (
              <li key={s.key} className={styles.step}>
                <span className={styles.stepIndex}>{i + 1}</span>
                <div>
                  <p className={styles.stepTitle}>
                    {s.title}
                    {s.gpu && <span className={styles.gpuTag}>model</span>}
                  </p>
                  <p className={styles.stepBody}>{s.body}</p>
                </div>
              </li>
            ))}
          </ol>
        </section>

        <section className={styles.section}>
          <h3 className={styles.sectionTitle}>What you can do here</h3>
          <ul className={styles.actions}>
            {ACTIONS.map((a) => (
              <li key={a.title}>
                <b>{a.title}.</b> <span>{a.body}</span>
              </li>
            ))}
          </ul>
        </section>

        <footer className={styles.foot}>
          <p className={styles.note}>
            Sample data from the public IEEE-CIS fraud dataset — no live payment system is
            connected. The models run on CPU by default; AMD GPUs are optional and used for
            high-throughput batch scoring.
          </p>
          <button type='button' className={styles.primary} onClick={onClose}>
            Got it
          </button>
        </footer>
      </div>
    </div>
  );
}
