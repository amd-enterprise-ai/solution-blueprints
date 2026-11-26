// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState } from "react";

import { DEFAULT_CHAT_QUESTION } from "../../defaults";
import { api } from "../../services/api";
import type { ChatMessage } from "../../types/api";
import { Button } from "../controls/Button";
import { Markdown } from "../controls/Markdown";
import styles from "./ChatPanel.module.css";

interface ChatPanelProps {
  /** The report the chat answers against. Empty until an analysis finishes. */
  report: string;
  /** The scan, passed through so follow-ups can ask about the image itself. */
  scan: string | null;
}

export function ChatPanel({ report, scan }: ChatPanelProps) {
  const [history, setHistory] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState(DEFAULT_CHAT_QUESTION);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const enabled = report.length > 0 && !sending;

  const send = async () => {
    const message = draft.trim();
    if (!message || !enabled) return;

    const asked: ChatMessage[] = [...history, { role: "user", content: message }];
    setHistory(asked);
    setDraft("");
    setSending(true);
    setError(null);

    try {
      const { reply } = await api.chat(message, report, history, scan);
      setHistory([...asked, { role: "assistant", content: reply }]);
    } catch (err) {
      // Put the question back rather than making the user retype it.
      setHistory(history);
      setDraft(message);
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  };

  return (
    <section className={styles.panel}>
      <h2 className={styles.heading}>Chat with the AI medical assistant</h2>
      <p className={styles.disclaimer}>
        For educational and demo purposes only. This is <strong>not medical advice</strong>.
      </p>

      <div className={styles.thread}>
        {report.length === 0 ? (
          <p className={styles.placeholder}>Run an analysis to ask follow-up questions.</p>
        ) : history.length === 0 ? (
          <p className={styles.placeholder}>
            Report generated. Ask a follow-up question when ready.
          </p>
        ) : (
          history.map((message, index) => (
            <div
              key={index}
              className={`${styles.message} ${message.role === "user" ? styles.user : styles.assistant}`}
            >
              {message.role === "user" ? (
                <p className={styles.userText}>{message.content}</p>
              ) : (
                <Markdown>{message.content}</Markdown>
              )}
            </div>
          ))
        )}
        {sending ? <p className={styles.placeholder}>Thinking...</p> : null}
      </div>

      {error ? (
        <p className={styles.error} role="alert">
          {error}
        </p>
      ) : null}

      <div className={styles.composer}>
        <input
          className={styles.input}
          value={draft}
          disabled={!enabled}
          placeholder="Type your question and press Enter..."
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") void send();
          }}
        />
        <Button variant="primary" disabled={!enabled || !draft.trim()} onClick={() => void send()}>
          Send
        </Button>
      </div>
    </section>
  );
}
