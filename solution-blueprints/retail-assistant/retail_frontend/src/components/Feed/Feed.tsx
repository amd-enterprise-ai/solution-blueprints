// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef } from "react";
import { renderReply } from "@/helpers/markdown";
import { SEEDS, type Seed } from "@/helpers/seeds";
import { AddedChip } from "@/components/AddedChip/AddedChip";
import { FadeImage } from "@/components/FadeImage/FadeImage";
import { ProductCarousel } from "@/components/ProductCarousel/ProductCarousel";
import type { FeedItem } from "@/state/types";
import styles from "./Feed.module.css";

interface FeedProps {
  items: FeedItem[];
  thinking: boolean;
  onSeed: (seed: Seed) => void;
}

const PIN_THRESHOLD = 48;

export function Feed({ items, thinking, onSeed }: FeedProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const pinnedRef = useRef(true);

  useEffect(() => {
    const scroller = scrollRef.current;
    const content = contentRef.current;
    if (!scroller || !content) return;
    const observer = new ResizeObserver(() => {
      if (pinnedRef.current) scroller.scrollTop = scroller.scrollHeight;
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const scroller = scrollRef.current;
    if (scroller && pinnedRef.current) scroller.scrollTop = scroller.scrollHeight;
  }, [items, thinking]);

  const trackPin = () => {
    const scroller = scrollRef.current;
    if (!scroller) return;
    const distance = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
    pinnedRef.current = distance < PIN_THRESHOLD;
  };

  return (
    <div ref={scrollRef} className={styles.feed} onScroll={trackPin}>
      <div ref={contentRef} className={styles.content}>
        {items.map((item) => {
          switch (item.kind) {
            case "welcome":
              return (
                <div key={item.id} className={styles.welcome}>
                  <h4>Welcome to the shop.</h4>
                  <p>
                    Ask me anything — I can <b>find products</b>, <b>match what goes together</b> or{" "}
                    <b>fill your cart to a budget</b>.
                  </p>
                </div>
              );

            case "seeds":
              return (
                <div key={item.id} className={styles.seeds}>
                  {SEEDS.map((seed) => (
                    <button key={seed.label} type='button' onClick={() => onSeed(seed)}>
                      {seed.label}
                    </button>
                  ))}
                </div>
              );

            case "user":
              return (
                <div key={item.id} className={styles.user}>
                  {item.image && <FadeImage className={styles.shot} src={item.image} alt='' />}
                  {item.text && <span>{item.text}</span>}
                </div>
              );

            case "assistant":
              return (
                <div key={item.id} className={styles.assistant}>
                  {renderReply(item.text)}
                </div>
              );

            case "cards":
              return <ProductCarousel key={item.id} id={item.id} skus={item.skus} page={item.page} />;

            case "added":
              return <AddedChip key={item.id} id={item.id} sku={item.sku} undone={item.undone} />;

            case "hint":
              return (
                <p key={item.id} className={styles.hint}>
                  {item.text}
                </p>
              );

            case "error":
              return (
                <p key={item.id} className={styles.error}>
                  {item.text}
                </p>
              );

            default:
              return null;
          }
        })}

        {thinking && (
          <div className={styles.thinking}>
            <i />
            <i />
            <i />
          </div>
        )}
      </div>
    </div>
  );
}
