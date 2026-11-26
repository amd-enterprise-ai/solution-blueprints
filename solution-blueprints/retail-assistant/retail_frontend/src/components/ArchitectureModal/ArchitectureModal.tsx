// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect } from "react";
import { useSession } from "@/state/SessionContext";
import styles from "./ArchitectureModal.module.css";

const NODES = [
  { key: "You", value: "Chat or\nupload a photo", gpu: false },
  { key: "Safety", value: "Check input\nbefore acting", gpu: true },
  { key: "Router", value: "Pick search,\noutfit, or cart", gpu: true },
  { key: "Search", value: "Text + keywords\none result list", gpu: false },
  { key: "Photo match", value: "Similar items\nfrom your image", gpu: false },
  { key: "Outfits", value: "Budget + style\nrules (CPU)", gpu: false },
  { key: "Reply", value: "Products +\nplain language", gpu: true },
  { key: "Safety", value: "Check output\nbefore you see it", gpu: false },
];

const META = [
  ["Language model", "Qwen3-32B — routing, reasoning, guardrails"],
  ["Retrieval", "Combines meaning-based search (embeddings + ChromaDB), photo similarity (CLIP), and keyword search (Postgres). Results are merged into one ranked list (RRF)"],
  ["Outfit builder", "Picks catalog items to fit your budget and style rules"],
  ["Compute", "2× AMD Instinct  GPUs"],
  ["Catalog", "100 SKUs — swap it for your own, no retraining"],
];

export function ArchitectureModal() {
  const { state, dispatch } = useSession();
  const close = () => dispatch({ type: "arch/close" });

  useEffect(() => {
    if (!state.archOpen) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") close();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  });

  if (!state.archOpen) return null;

  return (
      <div
          className={styles.overlay}
          onClick={(event) => {
            if (event.target === event.currentTarget) close();
          }}
      >
        <div className={styles.box}>
          <h3>Under the hood</h3>
          <p className={styles.sub}>
            Each message is checked for safety, routed to the right tool (search, outfit builder, or cart), and answered using only products from this catalog. Runs on your cluster, no external provider.
          </p>

          <div className={styles.flow}>
            {NODES.map((node, index) => (
                <div key={node.key} className={styles.step}>
                  <div className={`${styles.node} ${node.gpu ? styles.gpu : ""}`}>
                    <p className={styles.nodeKey}>{node.key}</p>
                    <p className={styles.nodeValue}>
                      {node.value.split("\n").map((line) => (
                          <span key={line}>{line}</span>
                      ))}
                    </p>
                  </div>
                  {index < NODES.length - 1 && <span className={styles.arrow}>→</span>}
                </div>
            ))}
          </div>

          <div className={styles.meta}>
            {META.map(([key, value]) => (
                <div key={key}>
                  <p className={styles.metaKey}>{key}</p>
                  <p className={styles.metaValue}>{value}</p>
                </div>
            ))}
          </div>

          <button type='button' className={styles.close} onClick={close} aria-label='Close'>
            ✕
          </button>
        </div>
      </div>
  );
}
