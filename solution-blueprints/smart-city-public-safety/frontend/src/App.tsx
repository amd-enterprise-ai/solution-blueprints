// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState, useCallback } from "react";
import { useAppSelector } from "./store";
import { selectMode } from "./features/app/appSelectors";
import TopBar from "./components/TopBar";
import MapPanel from "./components/MapPanel";
import MetricsPanel from "./components/MetricsPanel";
import CameraPanel from "./components/CameraPanel";
import PlanningPanel from "./components/PlanningPanel";

export default function App() {
  const mode = useAppSelector(selectMode);
  const [gpuSidebarOpen, setGpuSidebarOpen] = useState(true);

  const handleToggleSidebar = useCallback(() => {
    setGpuSidebarOpen((p) => !p);
  }, []);

  return (
    <>
      <TopBar />
      <div className={`main${gpuSidebarOpen ? "" : " main--sidebar-collapsed"}`}>
        <MapPanel />
        <div className="content-panel">
          <div className="content-panel__main">
            {/* Both panels stay mounted and are hidden by mode, so an in-progress report
                survives a tab switch. The camera tiles of a hidden panel disconnect
                after a few seconds and reconnect when it is shown again. */}
            <div
              style={{ height: "100%", display: mode === "ops" ? "block" : "none" }}
            >
              <CameraPanel />
            </div>
            <div
              style={{ height: "100%", display: mode === "ops" ? "none" : "block" }}
            >
              <PlanningPanel />
            </div>
          </div>
        </div>
        <MetricsPanel open={gpuSidebarOpen} onToggle={handleToggleSidebar} />
      </div>
    </>
  );
}
