// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { FormEvent, useEffect, useRef, useState } from "react";
import { AgentStatus, AgentStep, api } from "../api";

const EXAMPLES = [
  "What is in stock right now?",
  "Send the store 3 apples, 2 oranges and a kiwi.",
  "Check the shelves with the cameras and refill anything that is low.",
  "Is any fruit spilled on the line?",
];

function short(v: unknown, n = 160): string {
  const s = typeof v === "string" ? v : JSON.stringify(v);
  return s.length > n ? s.slice(0, n) + "…" : s;
}

export function AgentCard({ status, steps, onReset }: { status: AgentStatus; steps: AgentStep[]; onReset: () => void }) {
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const chat = useRef<HTMLDivElement>(null);

  useEffect(() => {
    chat.current?.scrollTo({ top: chat.current.scrollHeight });
  }, [steps.length, sending]);

  const send = async (text: string) => {
    if (!text.trim() || sending) return;
    setSending(true);
    setError("");
    setInput("");
    try {
      await api("/api/agent/chat", { message: text });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSending(false);
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    send(input);
  };
  const disabled = !status.configured || sending || status.busy;

  return (
    <div className="card agent">
      <div className="card-head">
        <h2>Operations agent</h2>
        <span className="hint">{status.model || ""}</span>
        <div className="controls">
          <button className="ghost" onClick={() => api("/api/agent/reset", {}).then(onReset)} title="Forget the conversation">
            New chat
          </button>
        </div>
      </div>
      <div className="chat" ref={chat}>
        {!status.configured && (
          <div className="msg system">No model endpoint is configured (LLM_BASE_URL), so the agent is off.</div>
        )}
        {status.configured && !status.ready && (
          <div className="msg system">Waiting for the model to load: {status.error || "…"}</div>
        )}
        {steps.length === 0 && status.configured && (
          <>
            <div className="msg system">Ask in plain language, for example:</div>
            <div className="examples">
              {EXAMPLES.map((x) => <button key={x} disabled={disabled} onClick={() => send(x)}>{x}</button>)}
            </div>
          </>
        )}
        {steps.map((s, i) => {
          if (s.kind === "user") return <div key={i} className="msg user">{s.text}</div>;
          if (s.kind === "answer") return <div key={i} className="msg answer">{s.text}</div>;
          if (s.kind === "tool_call")
            return (
              <div key={i} className="msg step">
                {s.thought && <div>{s.thought}</div>}
                → <b>{s.tool}</b>({short(s.args || {}, 120)})
              </div>
            );
          return (
            <div key={i} className={`msg step ${s.ok ? "" : "fail"}`}>
              ← <b>{s.tool}</b>: {short(s.result)}
            </div>
          );
        })}
        {(sending || status.busy) && <div className="msg system">Thinking…</div>}
        {error && <div className="msg system err">{error}</div>}
      </div>
      <form className="chat-form" onSubmit={submit}>
        <input value={input} onChange={(e) => setInput(e.target.value)} autoComplete="off"
          placeholder={status.configured ? "Message the agent…" : "Agent is off"} disabled={!status.configured} />
        <button type="submit" disabled={disabled || !input.trim()}>Send</button>
      </form>
    </div>
  );
}
