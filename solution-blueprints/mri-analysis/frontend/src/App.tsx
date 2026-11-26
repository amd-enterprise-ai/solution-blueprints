// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState } from "react";

import styles from "./App.module.css";
import { ChatPanel } from "./components/ChatPanel/ChatPanel";
import { Header } from "./components/Header/Header";
import { ResultTabs } from "./components/ResultTabs/ResultTabs";
import { ScanProgress } from "./components/ScanProgress/ScanProgress";
import { UploadPanel } from "./components/UploadPanel/UploadPanel";
import { DEFAULT_IMAGE_TYPE } from "./defaults";
import { useAnalysisJob } from "./hooks/useAnalysisJob";
import { useHealth } from "./hooks/useHealth";

export default function App() {
  const [file, setFile] = useState<File | null>(null);
  const [patientInfo, setPatientInfo] = useState("");
  const [imageType, setImageType] = useState(DEFAULT_IMAGE_TYPE);

  const health = useHealth();
  const analysis = useAnalysisJob();

  // The app container is Ready as soon as uvicorn binds, but the AIM takes minutes to
  // load its weights. Without this the first thing a user meets is a failed analysis.
  const llmReady = health?.status === "ok";

  return (
    <div className={styles.app}>
      <Header health={health} />

      <main className={styles.main}>
        <div className={styles.left}>
          <UploadPanel
            file={file}
            onFileChange={setFile}
            patientInfo={patientInfo}
            onPatientInfoChange={setPatientInfo}
            imageType={imageType}
            onImageTypeChange={setImageType}
            running={analysis.running}
            llmReady={llmReady}
            onAnalyze={() => {
              if (file) void analysis.start(file, patientInfo, imageType);
            }}
            onCancel={analysis.cancel}
          />

          <section className={styles.instructions}>
            <h2 className={styles.heading}>How to use this</h2>
            <ol className={styles.steps}>
              <li>
                Upload an MRI scan — DICOM (<code>.dcm</code>), NIfTI (<code>.nii</code>,{" "}
                <code>.nii.gz</code>), or a standard image (<code>.png</code>, <code>.jpg</code>,{" "}
                <code>.jpeg</code>).
              </li>
              <li>Add patient information if you have it — it gives the report more context.</li>
              <li>
                Pick an image type. It only guides how the report is phrased; the image
                processing is the same either way.
              </li>
              <li>Run the analysis, then review the tabs and ask follow-up questions.</li>
            </ol>
          </section>
        </div>

        <div className={styles.right}>
          {analysis.error ? (
            <p className={styles.error} role="alert">
              {analysis.error}
            </p>
          ) : null}

          {/* Shown until the AIM answers. Both wordings are honest about not knowing
              whether it is still loading or genuinely unreachable. */}
          {!llmReady && !analysis.running ? (
            <section className={styles.waiting} role="status" aria-live="polite">
              <span className={styles.spinner} aria-hidden="true" />
              <div>
                <p className={styles.waitingTitle}>
                  {health === null ? "Checking the LLM..." : "Waiting for the LLM to start"}
                </p>
                <p className={styles.waitingBody}>
                  The model is loaded onto the GPU when the deployment starts, which usually
                  takes a few minutes. Analysis stays disabled until it answers.
                </p>
              </div>
            </section>
          ) : null}

          {analysis.running ? <ScanProgress step={analysis.step} /> : null}

          {analysis.result ? (
            <ResultTabs result={analysis.result} />
          ) : (
            // Suppressed while waiting, so only one message occupies the panel.
            !analysis.running &&
            llmReady && (
              <section className={styles.placeholder}>
                <p>Results appear here once an analysis finishes.</p>
              </section>
            )
          )}

          {/* Remount on each new report so the previous conversation is cleared. */}
          <ChatPanel
            key={analysis.runId}
            report={analysis.result?.report ?? ""}
            scan={analysis.result?.scan ?? null}
          />
        </div>
      </main>
    </div>
  );
}
