// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback } from "react";
import { useAppSelector, useAppDispatch } from "../store";
import { selectMode } from "../features/app/appSelectors";
import { setMode } from "../features/app/appSlice";
import type { AppMode } from "../features/app/appSlice";
import { useAppTitle } from "../hooks/useAppTitle";
import amdLogo from "../assets/AMD_E_Wh_RGB.png";
import "../styles/components/TopBar.css";

export default function TopBar() {
  const dispatch = useAppDispatch();
  const mode = useAppSelector(selectMode);
  const title = useAppTitle();

  const handleModeSwitch = useCallback(
    (m: AppMode) => {
      if (m !== mode) dispatch(setMode(m));
    },
    [mode, dispatch],
  );

  return (
    <header className="topbar">
      <div className="brand">
        <div className="brand-lockup">
          <img className="brand-logo" src={amdLogo} alt="AMD" />
          <span>SOLUTION BLUEPRINTS</span>
        </div>
        <div className="brand-copy">
          <strong>{title}</strong>
          <span>
            Watch live camera feeds, track crowd alerts on the city map, and generate incident reports grounded in policy.
          </span>
        </div>
      </div>

      <div className="topbar__right">
        <div className="mode-switch">
          <button
            className={`mode-btn ${mode === "plan" ? "active" : ""}`}
            onClick={() => handleModeSwitch("plan")}
          >
            Analytics
          </button>
          <button
            className={`mode-btn ${mode === "ops" ? "active" : ""}`}
            onClick={() => handleModeSwitch("ops")}
          >
            Live Operations
          </button>
        </div>
      </div>
    </header>
  );
}
