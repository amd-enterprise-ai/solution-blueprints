// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useRef, useState } from "react";

import { ACCEPTED_FILE_TYPES, IMAGE_TYPES } from "../../defaults";
import { Button } from "../controls/Button";
import { Field, InfoTip, Select, TextArea } from "../controls/Controls";
import styles from "./UploadPanel.module.css";

interface UploadPanelProps {
  file: File | null;
  onFileChange: (file: File | null) => void;
  patientInfo: string;
  onPatientInfoChange: (value: string) => void;
  imageType: string;
  onImageTypeChange: (value: string) => void;
  running: boolean;
  /** False while the AIM is still loading; analysis would fail, so the button waits. */
  llmReady: boolean;
  onAnalyze: () => void;
  onCancel: () => void;
}

export function UploadPanel({
  file,
  onFileChange,
  patientInfo,
  onPatientInfoChange,
  imageType,
  onImageTypeChange,
  running,
  llmReady,
  onAnalyze,
  onCancel,
}: UploadPanelProps) {
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  return (
    <section className={styles.panel}>
      <h2 className={styles.heading}>Upload &amp; configuration</h2>

      <Field label="MRI scan" hint="DICOM (.dcm), NIfTI (.nii, .nii.gz), or an image (.png, .jpg, .jpeg).">
        <input
          ref={input}
          className={styles.fileInput}
          type="file"
          accept={ACCEPTED_FILE_TYPES}
          disabled={running}
          onChange={(event) => {
            onFileChange(event.target.files?.[0] ?? null);
            // Clear the input so picking the *same* file again still fires onChange.
            event.target.value = "";
          }}
        />
        <div className={styles.dropWrap}>
          <button
            type="button"
            className={`${styles.dropzone} ${dragging ? styles.dragging : ""}`}
            disabled={running}
            onClick={() => input.current?.click()}
            onDragOver={(event) => {
              event.preventDefault();
              if (!running) setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event) => {
              event.preventDefault();
              setDragging(false);
              if (running) return;
              const dropped = event.dataTransfer.files?.[0];
              if (dropped) onFileChange(dropped);
            }}
          >
            {file ? (
              <>
                <span className={styles.fileName}>{file.name}</span>
                <span className={styles.fileMeta}>
                  {(file.size / 1024 / 1024).toFixed(1)} MB — click to replace
                </span>
              </>
            ) : (
              <>
                <span className={styles.fileName}>Choose a scan</span>
                <span className={styles.fileMeta}>or drop one here</span>
              </>
            )}
          </button>

          {file && !running ? (
            <button
              type="button"
              className={styles.remove}
              title="Remove this scan"
              aria-label={`Remove ${file.name}`}
              onClick={() => {
                onFileChange(null);
                if (input.current) input.current.value = "";
              }}
            >
              ×
            </button>
          ) : null}
        </div>
      </Field>

      <Field
        label="Patient information (optional)"
        hint="Adds context to the AI report and chat. It does not change image processing or metrics."
      >
        <TextArea
          value={patientInfo}
          disabled={running}
          placeholder="Age: 45, Gender: Male, Clinical History: ..."
          onChange={(event) => onPatientInfoChange(event.target.value)}
        />
      </Field>

      <Field
        label="Image type (optional)"
        hint="Only tailors the AI report language; processing and metrics are unchanged."
      >
        <Select
          value={imageType}
          options={IMAGE_TYPES}
          disabled={running}
          onChange={(event) => onImageTypeChange(event.target.value)}
        />
      </Field>

      <div className={styles.actions}>
        <Button
          variant="primary"
          size="lg"
          disabled={running || file === null || !llmReady}
          onClick={onAnalyze}
        >
          {running ? "Analyzing..." : llmReady ? "Analyze MRI scan" : "Waiting for the LLM..."}
        </Button>
        {running ? (
          <Button variant="secondary" onClick={onCancel}>
            Cancel
          </Button>
        ) : null}
      </div>

      <InfoTip label="Large files">
        Files larger than 100 MB can take a long time to process (upload, decoding, and
        clustering).
      </InfoTip>
    </section>
  );
}
