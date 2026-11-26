// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState } from "react";

import type { Findings } from "../../types/api";
import { Button } from "../controls/Button";
import styles from "./ScanOverlay.module.css";

interface ScanOverlayProps {
  scan: string;
  findings: Findings | null;
}

/**
 * Tallest the scan may render, as a CSS length. Viewport-relative so a short screen
 * gets a shorter scan; the px value caps it on a tall one. Without this, a scan at
 * full column width pushed the processing-stages figure well below the fold.
 */
const MAX_SCAN_HEIGHT = "min(440px, 48vh)";

/** The scan with detected regions boxed on top. Boxes scale with the rendered image. */
export function ScanOverlay({ scan, findings }: ScanOverlayProps) {
  const [visible, setVisible] = useState(true);
  // Off by default: a scan can produce dozens of small regions, and a badge on each one
  // covers the very thing it points at. Hover shows one; this pins them all.
  const [numbered, setNumbered] = useState(false);
  // Fallback for when there are no findings to take the dimensions from.
  const [naturalRatio, setNaturalRatio] = useState<number | null>(null);
  const boxes = findings?.boxes ?? [];
  // Only worth a key when both kinds are on screen. A backend older than 0.4 sends no
  // "kind" at all, and advertising "darker" when none can appear would be misleading.
  const showLegend =
    boxes.some((b) => b.kind === "hypointense") && boxes.some((b) => b.kind !== "hypointense");

  const ratio = findings ? findings.width / findings.height : naturalRatio;
  // Anything taller than MAX_SCAN_HEIGHT at full width is narrowed until it fits, which
  // pillarboxes it against the frame. A square slice renders about 440 wide rather than
  // filling the column; only very wide scans still fill it. The frame itself stays full
  // width, so the block keeps lining up with the figure below.
  const innerStyle = ratio
    ? { width: `min(100%, calc(${MAX_SCAN_HEIGHT} * ${ratio.toFixed(4)}))` }
    : undefined;

  return (
    <div className={styles.wrap}>
      <div className={styles.bar}>
        <span className={styles.count}>
          {boxes.length === 0 ? (
            "No regions detected"
          ) : (
            <>
              {`${boxes.length} region${boxes.length === 1 ? "" : "s"} detected`}
              {showLegend ? (
                <span className={styles.legend}>
                  <span className={`${styles.swatch} ${styles.swatchBright}`} aria-hidden="true" />
                  brighter
                  <span className={`${styles.swatch} ${styles.swatchDark}`} aria-hidden="true" />
                  darker
                </span>
              ) : null}
            </>
          )}
        </span>
        {boxes.length > 0 ? (
          <span className={styles.actions}>
            <Button onClick={() => setNumbered((n) => !n)}>
              {numbered ? "Hide numbers" : "Show numbers"}
            </Button>
            <Button onClick={() => setVisible((v) => !v)}>
              {visible ? "Hide regions" : "Show regions"}
            </Button>
          </span>
        ) : null}
      </div>

      <div className={`${styles.frame} ${numbered ? styles.numbersOn : ""}`}>
        {/* Sized to the rendered scan, so the percentage-positioned boxes stay aligned
            with it. The padding lives on .frame, outside this element. */}
        <div className={styles.inner} style={innerStyle}>
          <img
            className={styles.image}
            src={scan}
            alt="MRI scan with detected regions"
            onLoad={(e) =>
              setNaturalRatio(e.currentTarget.naturalWidth / e.currentTarget.naturalHeight)
            }
          />
          {visible && findings
            ? boxes.map((b, i) => (
                <span
                  key={i}
                  className={`${styles.box} ${b.kind === "hypointense" ? styles.boxDark : ""}`}
                  style={{
                    left: `${(b.x / findings.width) * 100}%`,
                    top: `${(b.y / findings.height) * 100}%`,
                    width: `${(b.w / findings.width) * 100}%`,
                    height: `${(b.h / findings.height) * 100}%`,
                  }}
                >
                  <span
                    className={`${styles.label} ${
                      (b.y / findings.height) * 100 < 8 ? styles.labelBelow : ""
                    }`}
                  >
                    {i + 1}
                  </span>
                </span>
              ))
            : null}
        </div>
      </div>
    </div>
  );
}
