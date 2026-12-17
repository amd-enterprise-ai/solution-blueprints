// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from "react";
import { AgentStep, imageUrl, SimEvent } from "./api";
import { AgentCard } from "./components/AgentCard";
import { OrderCard, VisionCard } from "./components/Cards";
import { OrdersCard, SceneCard, StationsCard, StockCard } from "./components/Panels";
import logo from "./assets/AMD_E_Wh_RGB.png";
import { useLive } from "./useLive";

type LogLine = { t: string; text: string; cls: string };

const LOG_CLASS: Record<string, string> = {
  completed: "ok", item_packed: "ok", rejected: "err", failed: "err", error: "err",
  item_lost: "warn", item_short: "warn", skill_retry: "warn", stock_refilled: "warn",
};
const HIDDEN = new Set(["agent_step", "plan_ahead", "box_called", "box_exited", "shake"]);

function describe(ev: SimEvent): string {
  const { type, sim_time, event, stock, ...rest } = ev;
  void sim_time; void event; void stock;
  return `${type} ${JSON.stringify(rest)}`;
}

export default function App() {
  const [steps, setSteps] = useState<AgentStep[]>([]);
  const [log, setLog] = useState<LogLine[]>([]);
  const [paused, setPaused] = useState(false);
  const [image, setImage] = useState<string | null>(null);
  const pausedRef = useRef(paused);
  pausedRef.current = paused;
  const dialog = useRef<HTMLDialogElement>(null);
  const logBox = useRef<HTMLDivElement>(null);

  const onEvent = useCallback((ev: SimEvent) => {
    if (ev.type === "agent_step") {
      setSteps((s) => [...s.slice(-200), ev as unknown as AgentStep]);
      return;
    }
    if (HIDDEN.has(ev.type) || pausedRef.current) return;
    const t = typeof ev.sim_time === "number" ? `${ev.sim_time.toFixed(1)}s` : "";
    setLog((l) => [...l.slice(-300), { t, text: describe(ev), cls: LOG_CLASS[ev.type] || "" }]);
  }, []);

  const { state, connected, refresh } = useLive(onEvent);

  useEffect(() => {
    logBox.current?.scrollTo({ top: logBox.current.scrollHeight });
  }, [log.length]);
  useEffect(() => {
    if (image) dialog.current?.showModal();
  }, [image]);
  const title = state?.title || "Warehouse Restocking";
  useEffect(() => {
    document.title = title;
  }, [title]);

  const model = state?.agent;
  const modelPill = !model ? ["model …", ""] : !model.configured ? ["agent off", "warn"]
    : model.ready ? [`model ready`, "ok"] : ["model loading", "warn"];

  return (
    <>
      <header>
        <div className="brand">
          <div className="brand-lockup">
            <img className="brand-logo" src={logo} alt="AMD" />
            <span>SOLUTION BLUEPRINTS</span>
          </div>
          <div className="brand-copy">
            <strong>{title}</strong>
            <span>Ask the agent for a delivery or place an order, then watch the robots pack and ship it.</span>
          </div>
        </div>
        <div className="pills">
          <span className="pill">sim {state ? state.sim_time.toFixed(1) : "0.0"} s</span>
          <span className={`pill ${modelPill[1]}`} title={model?.model || model?.error || ""}>{modelPill[0]}</span>
          <span className={`pill ${connected ? "ok" : "err"}`}>{connected ? "connected" : "disconnected"}</span>
        </div>
      </header>
      {!state ? (
        <div className="loading">Connecting to the simulation…</div>
      ) : (
        <main>
          <section className="col-left">
            <SceneCard state={state} refresh={refresh} />
            <div className="row">
              <StockCard state={state} />
              <StationsCard state={state} />
            </div>
            <OrdersCard state={state} onImage={setImage} />
          </section>
          <section className="col-right">
            <AgentCard status={state.agent} steps={steps} onReset={() => setSteps([])} />
            <OrderCard state={state} />
            <VisionCard state={state} results={state.vision} onImage={setImage} />
          </section>
          <section className="card log-card">
            <div className="card-head">
              <h2>Event log</h2>
              <label className="check">
                <input type="checkbox" checked={paused} onChange={(e) => setPaused(e.target.checked)} /> Pause
              </label>
            </div>
            <div className="log" ref={logBox}>
              {log.map((l, i) => (
                <div key={i} className={l.cls}><span className="t">{l.t}</span>{l.text}</div>
              ))}
            </div>
          </section>
        </main>
      )}
      <dialog ref={dialog} onClose={() => setImage(null)}>
        {image && <img src={imageUrl(image)} alt="Camera image used by the vision check" />}
        <form method="dialog"><button>Close</button></form>
      </dialog>
    </>
  );
}
