// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { ReactNode, useState } from "react";
import { api, Counts, fmtCounts, imageUrl, State, VisionResult } from "../api";
import { Dot } from "./Panels";

type Reply = { type: string; request_id?: string; will_ship?: Counts; shortage?: Counts; reason?: string };

export function OrderCard({ state }: { state: State }) {
  const [counts, setCounts] = useState<Counts>({});
  const [orderId, setOrderId] = useState("");
  const [partial, setPartial] = useState(true);
  const [flash, setFlash] = useState<{ cls: string; text: string } | null>(null);
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  const cap = state.box_capacity;

  const step = (item: string, d: number) =>
    setCounts((c) => {
      const sum = Object.values(c).reduce((a, b) => a + b, 0);
      if (d > 0 && sum >= cap) return c;
      return { ...c, [item]: Math.max(0, (c[item] || 0) + d) };
    });

  const show = (r: Reply) => {
    if (r.type === "rejected")
      setFlash({ cls: "err", text: `${r.request_id} rejected (${r.reason}): missing ${fmtCounts(r.shortage)}` });
    else if (r.shortage && Object.keys(r.shortage).length)
      setFlash({ cls: "warn", text: `${r.request_id} accepted, ships ${fmtCounts(r.will_ship)}; short ${fmtCounts(r.shortage)}` });
    else setFlash({ cls: "ok", text: `${r.request_id} accepted, ships ${fmtCounts(r.will_ship)}` });
  };
  const run = async (fn: () => Promise<Reply>) => {
    try {
      show(await fn());
    } catch (e) {
      setFlash({ cls: "err", text: (e as Error).message });
    }
  };
  const submit = () =>
    run(async () => {
      const items = Object.fromEntries(Object.entries(counts).filter(([, n]) => n > 0));
      const r = await api<Reply>("/api/order", { items, allow_partial: partial, request_id: orderId || undefined });
      setCounts({});
      setOrderId("");
      return r;
    });

  return (
    <div className="card">
      <div className="card-head"><h2>New order</h2></div>
      <div className="order-items">
        {state.items.map((i) => (
          <div className="stepper" key={i}>
            <span className="name"><Dot item={i} />{i}</span>
            <button onClick={() => step(i, -1)} aria-label={`fewer ${i}`}>−</button>
            <span className="count">{counts[i] || 0}</span>
            <button onClick={() => step(i, 1)} aria-label={`more ${i}`}>+</button>
          </div>
        ))}
      </div>
      <div className="order-foot">
        <input className="grow" placeholder="Order ID (optional)" value={orderId} onChange={(e) => setOrderId(e.target.value)} />
        <label className="check">
          <input type="checkbox" checked={partial} onChange={(e) => setPartial(e.target.checked)} /> Allow partial
        </label>
      </div>
      <div className="order-foot">
        <span className="hint push">{total} of {cap} items</span>
        <button className="ghost" onClick={() => run(() => api<Reply>("/api/order/random", {}))}>Random order</button>
        <button disabled={total === 0} onClick={submit}>Submit</button>
      </div>
      <div className={`flash ${flash?.cls || ""}`}>{flash?.text}</div>
    </div>
  );
}

function Verdict({ ok, children }: { ok: boolean | null | undefined; children: ReactNode }) {
  const cls = ok === true ? "ok" : ok === false ? "warn" : "err";
  return <span className={`badge ${cls}`}>{children}</span>;
}

function VisionItem({ r, onImage }: { r: VisionResult; onImage: (id: string) => void }) {
  const when = typeof r.sim_time === "number" ? `${r.sim_time.toFixed(0)} s` : "";
  const thumb = (id: string) => <img src={imageUrl(id)} alt="" onClick={() => onImage(id)} />;
  if (r.type === "box_inspected")
    return (
      <div className="vresult">
        <div className="title">
          <b>Box QA</b> {r.request_id}
          <Verdict ok={r.verdict === "pass" ? true : r.verdict === "mismatch" ? false : null}>{r.verdict}</Verdict>
          <span className="when">{when}</span>
        </div>
        <div className="vcell">
          {r.image_id && thumb(r.image_id)}
          <div className="txt">
            packed {fmtCounts(r.expected)} · model saw {fmtCounts(r.observed)}
            <div className="hint">
              {r.error || (r.model_correct ? "model count matches the simulator" : `simulator: ${fmtCounts(r.truth)}`)}
            </div>
          </div>
        </div>
      </div>
    );
  if (r.type === "crate_check")
    return (
      <div className="vresult">
        <div className="title">
          <b>Crate check</b> <Dot item={r.item || ""} />{r.item}
          <Verdict ok={r.error ? null : !r.missed && !r.false_flags}>
            {r.error ? "error" : `${r.flagged} set aside`}
          </Verdict>
          <span className="when">{when}</span>
        </div>
        <div className="vcell">
          {r.image_id && thumb(r.image_id)}
          <div className="txt">
            model flagged {r.flagged ?? "?"} of {r.shown} fruit as bruised
            <div className="hint">
              {r.error ||
                `simulator: ${r.truth_bruised} bruised; found ${r.found}, missed ${r.missed}, wrongly flagged ${r.false_flags}`}
            </div>
          </div>
        </div>
      </div>
    );
  return (
    <div className="vresult">
      <div className="title">
        <b>Spill check</b> <span className="hint">{r.summary}</span><span className="when">{when}</span>
      </div>
      <div className="rows">
        {r.stations?.map((s) => (
          <div className="vcell" key={s.station}>
            {thumb(s.image_id)}
            <div className="txt">
              {s.station.replace("_", " ")}:{" "}
              <Verdict ok={s.agrees}>{s.spilled ? "spill seen" : s.spilled === false ? "clear" : "error"}</Verdict>
              <div className="hint">{s.error || `${s.where || ""} (simulator: ${s.truth_count} stray)`}</div>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function VisionCard({ state, results, onImage }: { state: State; results: VisionResult[]; onImage: (id: string) => void }) {
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const run = async (what: "shelves" | "spills") => {
    setBusy(what);
    setError("");
    try {
      await api(`/api/inspect/${what}`, {});
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  };
  const off = !state.perception.enabled;
  return (
    <div className="card vision-card">
      <div className="card-head">
        <h2>Vision checks</h2>
        <div className="controls">
          <button className="ghost" disabled={off || !!busy} onClick={() => run("shelves")}>
            {busy === "shelves" ? "Auditing…" : "Audit shelves"}
          </button>
          <button className="ghost" disabled={off || !!busy} onClick={() => run("spills")}>
            {busy === "spills" ? "Checking…" : "Check spills"}
          </button>
        </div>
      </div>
      <div className="vision">
        {error && <div className="flash err">{error}</div>}
        {off && <div className="hint">Vision checks need the model endpoint (LLM_BASE_URL).</div>}
        {!off && results.length === 0 && (
          <div className="hint">
            Every crate is checked for bruised fruit before picking, and every box before it ships. Results appear here.
          </div>
        )}
        {[...results].reverse().map((r, i) => (
          <VisionItem key={`${r.type}-${r.image_id || r.stations?.[0]?.image_id || i}`} r={r} onImage={onImage} />
        ))}
      </div>
    </div>
  );
}
