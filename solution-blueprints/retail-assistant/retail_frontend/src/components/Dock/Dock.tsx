// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useCallback, useEffect, useRef, useState } from "react";
import type { DragEvent } from "react";
import { Composer } from "@/components/Composer/Composer";
import { DockMenu } from "@/components/DockMenu/DockMenu";
import { Feed } from "@/components/Feed/Feed";
import { TraceLine } from "@/components/TraceLine/TraceLine";
import { readImageFile } from "@/helpers/image";
import type { PendingImage } from "@/helpers/image";
import type { Seed } from "@/helpers/seeds";
import { useSession } from "@/state/SessionContext";
import styles from "./Dock.module.css";

export function Dock() {
  const { state, dispatch, sendTurn, startOver } = useSession();
  const { dockExpanded, cartOpen, phase, streaming, route, activeBubbleId, menuOpen } = state;

  const [image, setImage] = useState<PendingImage | null>(null);
  const [imageError, setImageError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const stowed = phase === "order";
  const thinking = streaming && activeBubbleId === null;

  const attach = useCallback(
    async (file: File) => {
      try {
        setImage(await readImageFile(file));
        setImageError(null);
        dispatch({ type: "dock/expand" });
      } catch (error) {
        setImageError((error as Error).message);
      }
    },
    [dispatch],
  );

  useEffect(() => {
    const swallow = (event: globalThis.DragEvent) => event.preventDefault();
    window.addEventListener("dragover", swallow);
    window.addEventListener("drop", swallow);
    return () => {
      window.removeEventListener("dragover", swallow);
      window.removeEventListener("drop", swallow);
    };
  }, []);

  const onDragOver = (event: DragEvent<HTMLElement>) => {
    if (![...event.dataTransfer.types].includes("Files")) return;
    event.preventDefault();
    setDragging(true);
  };

  const onDragLeave = (event: DragEvent<HTMLElement>) => {
    if (event.currentTarget.contains(event.relatedTarget as Node)) return;
    setDragging(false);
  };

  const onDrop = (event: DragEvent<HTMLElement>) => {
    event.preventDefault();
    setDragging(false);
    const file = [...event.dataTransfer.files].find((item) => item.type.startsWith("image/"));
    if (file) void attach(file);
  };

  const send = (text: string) => {
    sendTurn(text, image?.dataUri);
    setImage(null);
    setImageError(null);
  };

  const onSeed = (seed: Seed) => {
    if (seed.kind === "image") {
      fileRef.current?.click();
      return;
    }
    sendTurn(seed.label);
  };

  return (
    <section
      className={[
        styles.dock,
        dockExpanded ? styles.expanded : styles.collapsed,
        cartOpen ? styles.shiftCart : "",
        stowed ? styles.stowed : "",
        dragging ? styles.dragover : "",
      ]
        .filter(Boolean)
        .join(" ")}
      aria-label='Shop Assist'
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      <header className={styles.header}>
        <span className={styles.wordmark}>
          SHOP<b>ASSIST</b>
        </span>
        <span className={styles.online}>
          <i />
          Online
        </span>
        <button
          type='button'
          className={styles.collapse}
          onClick={() => dispatch({ type: dockExpanded ? "dock/collapse" : "dock/expand" })}
          aria-label={dockExpanded ? "Collapse assistant" : "Expand assistant"}
        >
          <svg width='17' height='17' viewBox='0 0 17 17' fill='none'>
            <path
              d='M12.9166 13L3.74992 13M4.83325 0.833328H11.8333C13.2334 0.833328 13.9334 0.833328 14.4682 1.10581C14.9386 1.3455 15.3211 1.72795 15.5608 2.19835C15.8333 2.73313 15.8333 3.4332 15.8333 4.83333V11.8333C15.8333 13.2335 15.8333 13.9335 15.5608 14.4683C15.3211 14.9387 14.9386 15.3212 14.4682 15.5608C13.9334 15.8333 13.2334 15.8333 11.8333 15.8333H4.83325C3.43312 15.8333 2.73305 15.8333 2.19828 15.5608C1.72787 15.3212 1.34542 14.9387 1.10574 14.4683C0.833252 13.9335 0.833252 13.2335 0.833252 11.8333V4.83333C0.833252 3.4332 0.833252 2.73313 1.10574 2.19835C1.34542 1.72795 1.72787 1.3455 2.19828 1.10581C2.73305 0.833328 3.43312 0.833328 4.83325 0.833328Z'
              stroke='currentColor'
              strokeWidth='1.66667'
              strokeLinecap='round'
              strokeLinejoin='round'
            />
          </svg>
        </button>
      </header>

      {dockExpanded && (
        <>
          <Feed items={state.feed} thinking={thinking} onSeed={onSeed} />

          <div className={styles.footer}>
            <DockMenu
              open={menuOpen}
              onClose={() => dispatch({ type: "dock/closeMenu" })}
              onStartOver={startOver}
              onArchitecture={() => dispatch({ type: "arch/open" })}
            />
            <TraceLine active={streaming} route={route} />
            <Composer
              image={image}
              error={imageError}
              onSend={send}
              onAttach={() => fileRef.current?.click()}
              onClearImage={() => setImage(null)}
              onToggleMenu={() => dispatch({ type: "dock/toggleMenu" })}
            />
          </div>
        </>
      )}

      <input
        ref={fileRef}
        type='file'
        accept='image/*'
        hidden
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) void attach(file);
        }}
      />
    </section>
  );
}
