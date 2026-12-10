// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState, useCallback, useEffect } from "react";
import { AboutModal } from "./components/AboutModal/AboutModal";
import { Header } from "./components/Header/Header";
import { WarmupView } from "./components/WarmupView/WarmupView";
import { LiveView } from "./components/LiveView/LiveView";
import { useStreamEvents } from "./hooks/useStreamEvents";
import { useStreamControl } from "./hooks/useStreamControl";
import { useWarmupStatus } from "./hooks/useWarmupStatus";
import { api } from "./services/api";
import type { TabId } from "./types/api";
import styles from "./App.module.css";

const ABOUT_SEEN_KEY = "ffd.about.seen";
const DEFAULT_APP_TITLE = "FinTech Fraud Detection";

export default function App() {
  const [tab, setTab] = useState<TabId>("warmup");
  const [appTitle, setAppTitle] = useState(DEFAULT_APP_TITLE);

  useEffect(() => {
    api
      .config()
      .then((c) => {
        if (c.app_title) {
          setAppTitle(c.app_title);
          document.title = c.app_title;
        }
      })
      .catch(() => {});
  }, []);
  const [aboutOpen, setAboutOpen] = useState(() => !sessionStorage.getItem(ABOUT_SEEN_KEY));

  const closeAbout = useCallback(() => {
    sessionStorage.setItem(ABOUT_SEEN_KEY, "1");
    setAboutOpen(false);
  }, []);
  const stream = useStreamEvents();
  const control = useStreamControl();
  const warmup = useWarmupStatus();

  // Resuming from pause keeps the accumulated view; any other start (after a
  // stop, which rewinds the backend to the beginning) is a fresh run, so flush
  // the on-screen transactions and metrics before restarting.
  const handleStart = useCallback(() => {
    if (stream.streamState !== "paused") {
      stream.reset();
    }
    control.start();
  }, [stream.streamState, stream.reset, control.start]);

  return (
    <div className={styles.app} data-theme='dark'>
      <Header
        appTitle={appTitle}
        streamState={stream.streamState}
        connected={stream.connected}
        systemReady={warmup.ready}
        activeTab={tab}
        onChangeTab={setTab}
        onStart={handleStart}
        onPause={control.pause}
        onStop={control.stop}
        onOpenAbout={() => setAboutOpen(true)}
      />
      <AboutModal open={aboutOpen} onClose={closeAbout} />
      <div className={styles.viewport}>
        {tab === "warmup" && (
          <WarmupView onGoLive={() => setTab("live")} status={warmup.status} unreachable={warmup.unreachable} />
        )}
        {tab === "live" && <LiveView stream={stream} />}
      </div>
    </div>
  );
}
