// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState } from "react";
import { api, fmtCounts, ITEM_COLORS, Order, State } from "../api";

export function SceneCard({ state, refresh }: { state: State; refresh: () => Promise<void> }) {
  const setView = async (view: { camera?: string; panel?: boolean }) => {
    await api("/api/view", view);
    await refresh();
  };
  return (
    <div className="card scene">
      <div className="card-head">
        <h2>Live scene</h2>
        <div className="controls">
          <label>
            Camera{" "}
            <select value={state.camera} onChange={(e) => setView({ camera: e.target.value })}>
              {state.cameras.map((c) => <option key={c}>{c}</option>)}
            </select>
          </label>
          <label className="check">
            <input type="checkbox" checked={state.panel} onChange={(e) => setView({ panel: e.target.checked })} />
            Info panel
          </label>
        </div>
      </div>
      <img src="/stream.mjpg" alt="Live camera stream of the simulation" />
    </div>
  );
}

export function Dot({ item }: { item: string }) {
  return <span className="dot" style={{ background: ITEM_COLORS[item] || "#888" }} />;
}

export function StockCard({ state }: { state: State }) {
  const [item, setItem] = useState("");
  const [count, setCount] = useState("");
  const [msg, setMsg] = useState("");
  const refill = async () => {
    try {
      const r = await api<{ moved: Record<string, number> }>("/api/refill", {
        item: item || undefined,
        count: count ? Number(count) : undefined,
      });
      setMsg(`Delivered: ${fmtCounts(r.moved)}`);
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  return (
    <div className="card grow">
      <div className="card-head">
        <h2>Stock</h2>
        <div className="controls">
          <select value={item} onChange={(e) => setItem(e.target.value)}>
            <option value="">all products</option>
            {state.items.map((i) => <option key={i}>{i}</option>)}
          </select>
          <input type="number" min={1} max={36} placeholder="count" title="Empty: fill up" value={count}
            onChange={(e) => setCount(e.target.value)} />
          <button onClick={refill}>Refill</button>
        </div>
      </div>
      <table>
        <thead>
          <tr><th>Product</th><th>On shelf</th><th>Bruised</th><th>Reserved</th><th>Available</th><th>Shipped</th><th>Lost</th></tr>
        </thead>
        <tbody>
          {state.items.map((i) => {
            const s = state.stock[i];
            return (
              <tr key={i}>
                <td><Dot item={i} />{i}</td>
                <td className="num">{s.on_shelf}</td>
                <td className="num" title="set aside by the crate check">{s.rejected || 0}</td>
                <td className="num">{s.reserved}</td>
                <td className="num">{s.available}</td>
                <td className="num">{s.shipped_total}</td>
                <td className="num">{s.lost_total || 0}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {msg && <div className="hint top-gap">{msg}</div>}
    </div>
  );
}

export function StationsCard({ state }: { state: State }) {
  const [interval, setIntervalS] = useState(String(state.auto.interval_s));
  return (
    <div className="card">
      <div className="card-head"><h2>Stations</h2></div>
      <ul className="stations">
        {state.stations.map((s) => (
          <li key={s.name}>
            {s.name.replace("_", " ")} <span className="hint">({s.items.join(", ")})</span>
            <span className={`state ${s.state === "idle" ? "" : "busy"}`}>{s.state}</span>
          </li>
        ))}
      </ul>
      <div className="auto">
        <label className="check">
          <input type="checkbox" checked={state.auto.enabled}
            onChange={(e) => api("/api/auto", { enabled: e.target.checked, interval_s: Number(interval) })} />
          Automatic orders every
        </label>
        <input type="number" min={5} max={3600} value={interval} onChange={(e) => setIntervalS(e.target.value)}
          onBlur={() => api("/api/auto", { interval_s: Number(interval) })} /> s
      </div>
    </div>
  );
}

const STATUS_CLASS: Record<string, string> = {
  completed: "ok", running: "warn", dispatched: "warn", queued: "dim", rejected: "err", failed: "err",
};

function QaBadge({ order, onImage }: { order: Order; onImage: (id: string) => void }) {
  const qa = order.box_qa;
  if (!qa) return <span className="hint">{order.status === "dispatched" ? "inspecting…" : "–"}</span>;
  const cls = qa.verdict === "pass" ? "ok" : qa.verdict === "mismatch" ? "warn" : "err";
  const image = qa.image_id;
  return (
    <span>
      <span className={`badge ${cls}`}>{qa.verdict}</span>{" "}
      {qa.verdict === "mismatch" && <span className="hint">saw {fmtCounts(qa.observed)} </span>}
      {image && <a href="#" onClick={(e) => { e.preventDefault(); onImage(image); }}>photo</a>}
    </span>
  );
}

export function OrdersCard({ state, onImage }: { state: State; onImage: (id: string) => void }) {
  return (
    <div className="card">
      <div className="card-head">
        <h2>Orders</h2>
        <span className="hint">{state.queue.length ? `${state.queue.length} waiting for a box` : ""}</span>
      </div>
      <table className="orders">
        <thead><tr><th>Order</th><th>Ordered</th><th>Packed</th><th>Status</th><th>Box QA (vision)</th></tr></thead>
        <tbody>
          {state.orders.length === 0 && <tr><td colSpan={5} className="hint">No orders yet.</td></tr>}
          {state.orders.map((o) => {
            const partial = o.status === "completed" && Object.keys(o.shortage).length > 0;
            return (
              <tr key={o.request_id}>
                <td>{o.request_id}</td>
                <td>{fmtCounts(o.items)}</td>
                <td>{fmtCounts(o.packed)}</td>
                <td>
                  <span className={`badge ${partial ? "warn" : STATUS_CLASS[o.status] || "dim"}`}>
                    {partial ? "partial" : o.status}
                  </span>
                  {Object.keys(o.shortage).length > 0 && <span className="hint"> short {fmtCounts(o.shortage)}</span>}
                </td>
                <td><QaBadge order={o} onImage={onImage} /></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
