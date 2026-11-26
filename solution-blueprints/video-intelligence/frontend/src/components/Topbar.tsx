// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import amdLogo from "../assets/AMD_E_Wh_RGB.png";
import { api, lastPart, sleep, type Health } from "../api";

export default function Topbar({ onSettings }: { onSettings: () => void }) {
  const [health, setHealth] = useState<Health | null>(null);

  useEffect(() => {
    let live = true;
    // The tracker can come up after the app, so ask until it has reported its model.
    (async () => {
      while (live) {
        try {
          const h = await api<Health>("/api/health");
          if (!live) return;
          setHealth(h);
          if (h.title) document.title = h.title;
          if (h.track_model) return;
        } catch {
          /* server still starting */
        }
        await sleep(5000);
      }
    })();
    return () => {
      live = false;
    };
  }, []);

  return (
    <header className="topbar">
      <div className="brand">
        <div className="brand-lockup">
          <img className="brand-logo" src={amdLogo} alt="AMD" />
          <span>SOLUTION BLUEPRINTS</span>
        </div>
        <div className="brand-copy">
          <strong>{health?.title ?? "Video Intelligence"}</strong>
          <span>Search, summarize, and track objects in recorded video, with answers cited to the exact moment.</span>
        </div>
      </div>
      <div className="topbar-right">
        <div className="models">
          <span>VLM <b>{lastPart(health?.vlm_model)}</b></span>
          <span>LLM <b>{lastPart(health?.llm_model)}</b></span>
          <span>Object Detection <b>{lastPart(health?.track_model)}</b></span>
        </div>
        <button className="ghost small" onClick={onSettings}>Settings</button>
      </div>
    </header>
  );
}
