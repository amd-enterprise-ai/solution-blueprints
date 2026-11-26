// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import {useSession} from "@/state/SessionContext";
import styles from "./IntroModal.module.css";

export function IntroModal() {
  const {state, dispatch} = useSession();
  if (state.phase !== "intro") return null;

  const proceed = () => dispatch({type: "intro/proceed"});

  return (
      <div className={styles.overlay}>
        <div className={styles.box}>
          <header className={styles.head}>
            <p className={styles.eyebrow}>RT-1 · Blueprint demo</p>
            <h2>
              Shop<b>Assist</b>
            </h2>
            <p className={styles.lede}>
              Browse and shop a <b>100-item spring/summer catalog</b> by chatting. Describe what you want, send in a photo, build an outfit, or update your cart.
            </p>
          </header>

          <div className={styles.body}>
            <h4>What you can do here</h4>
            <ul className={styles.list}>
              <li>
                <div>
                  <b>Search with your own words.</b>{" "}
                  <span>
                    Tell the assistant what you&apos;re looking for. For example “linen shorts under $50” or
                    “something for a beach wedding.” You can narrow results with follow-ups like “something
                    cheaper,” “in navy,” or “show me the second one.”
                  </span>
                </div>
              </li>
              <li>
                <div>
                  <b>Shop from a photo.</b>{" "}
                  <span>
                  Upload a picture of an item you like. The assistant finds similar pieces in this catalog, same
                  kind of look, cut, and colours even if you don&apos;t know the product name.
                </span>
                </div>
              </li>
              <li>
                <div>
                  <b>Build a full outfit.</b>{" "}
                  <span>
                  Pick one item (or ask for a whole look). The assistant suggests pieces that go together — top,
                  bottom, shoes, and accessories — based on this store&apos;s catalog.
                </span>
                </div>
              </li>
              <li>
                <div>
                  <b>Stay within your budget.</b>{" "}
                  <span>
                  Say how much you want to spend, for example “put together an outfit for $200.” The assistant
                  fills in the look without going over your limit.
                </span>
                </div>
              </li>
              <li>
                <div>
                  <b>Update your cart by talking.</b>{" "}
                  <span>
                    Add items, change quantities, or remove things by asking, for example “add the second one,”
                    “make it two,” or “remove the sneakers.” Adding is instant; removing asks you to confirm so
                    nothing disappears by mistake.
                  </span>
                </div>
              </li>
            </ul>
          </div>

          <footer className={styles.foot}>
            <p className={styles.note}>
              This is a <b>demo</b> — not a live checkout.<br/>
              Prices and items are sample catalog data.
            </p>
            <button type='button' className={styles.secondary}
                    onClick={() => dispatch({type: "arch/open"})}>
              Architecture
            </button>
            <button type='button' className={styles.primary} onClick={proceed}>
              Proceed
            </button>
          </footer>

          <button type='button' className={styles.close} onClick={proceed} aria-label='Close'>
            ✕
          </button>
        </div>
      </div>
  );
}
