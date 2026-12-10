// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState } from "react";
import styles from "./TestTransaction.module.css";
import { api } from "../../services/api";
import type { ScoredTransaction } from "../../types/api";
import { InfoTip } from "../InfoTip/InfoTip";

interface TestTransactionProps {
  selectedId: number | null;
  onScored: (txn: ScoredTransaction) => void;
}

// TransactionDT is seconds from the dataset epoch; the rules read the hour as
// (TransactionDT / 3600) % 24.
const FIXED_DAY = 142;
const DAY_SEC = 86400;

const dtFor = (hour: number): number => FIXED_DAY * DAY_SEC + hour * 3600;

interface Preset {
  key: string;
  hour: number;
  label: string;
  note: string;
  why: string[];
  look: string;
  tx: Record<string, unknown>;
}

const PRESETS: Preset[] = [
  {
    key: "ordinary",
    why: ["Low amount on a debit card, early afternoon.", "Recipient domain is outside the elevated-fraud set.", "Card has only been used twice before, so nothing looks rushed."],
    look: "Amount, Card type, Email domain — then Explainability, which stays empty.",
    hour: 14,
    label: "Ordinary purchase",
    note: "Nothing unusual",
    tx: {
      TransactionAmt: 42.5,
      ProductCD: "W",
      card1: 7919,
      card4: "visa",
      card6: "debit",
      addr1: 204,
      addr2: 87,
      P_emaildomain: "anonymous.com",
      R_emaildomain: "anonymous.com",
      DeviceType: "desktop",
      C1: 2,
      D1: 240,
    },
  },
  {
    key: "r030",
    why: ["Card-type product (ProductCD=C), which carries ~3.3x the base fraud rate.", "The card has 22 recent transactions — well past the rule's threshold.", "Paying a recipient domain with an elevated fraud rate.", "Any one alone is weak; all three together is rule R030."],
    look: "Product and Email domain — then Explainability for R030.",
    hour: 13,
    label: "High-risk profile",
    note: "Card-type product, busy card, risky recipient",
    tx: {
      TransactionAmt: 890.0,
      ProductCD: "C",
      card1: 15885,
      card4: "mastercard",
      card6: "credit",
      addr1: 299,
      addr2: 87,
      P_emaildomain: "gmail.com",
      R_emaildomain: "gmail.com",
      DeviceType: "mobile",
      C1: 22,
      D1: 95,
    },
  },
  {
    key: "r032",
    why: ["Credit card, not debit.", "Timed at 07:00, inside the 05:00-10:00 window the data shows as high risk.", "Recipient domain is in the elevated-fraud set.", "The hour alone means little; combined with the other two it is rule R032."],
    look: "Card type and Timestamp — then Explainability for R032 and R013.",
    hour: 7,
    label: "Credit card at a risky hour",
    note: "Credit card, 07:00, risky recipient",
    tx: {
      TransactionAmt: 654.0,
      ProductCD: "W",
      card1: 12695,
      card4: "visa",
      card6: "credit",
      addr1: 325,
      addr2: 87,
      P_emaildomain: "outlook.com",
      R_emaildomain: "hotmail.com",
      DeviceType: "mobile",
      C1: 3,
      D1: 180,
    },
  },
  {
    key: "r022",
    why: ["The card was first seen only 3 days ago.", "It has already run 11 transactions in that time.", "New but busy is a real fraud pattern — rule R022."],
    look: "These two signals are not in the field list; read the Explainability text for R022.",
    hour: 21,
    label: "New but busy card",
    note: "First seen 3 days ago, already 11 transactions",
    tx: {
      TransactionAmt: 310.0,
      ProductCD: "W",
      card1: 10369,
      card4: "visa",
      card6: "debit",
      addr1: 181,
      addr2: 87,
      P_emaildomain: "gmail.com",
      R_emaildomain: "anonymous.com",
      DeviceType: "desktop",
      C1: 11,
      D1: 3,
    },
  },
];

export function TestTransaction({ selectedId, onScored }: TestTransactionProps) {
  const [pending, setPending] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<{ key: string; id: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const active = lastResult && lastResult.id === selectedId ? lastResult.key : null;

  const run = async (preset: Preset) => {
    setPending(preset.key);
    setError(null);
    try {
      const tx = { ...preset.tx, TransactionDT: dtFor(preset.hour) };
      const scored = await api.scoreTransaction(tx);
      setLastResult({ key: preset.key, id: scored.transaction_id });
      onScored(scored);
    } catch {
      setError("Scoring failed — is the backend reachable?");
    } finally {
      setPending(null);
    }
  };

  return (
    <div className={styles.wrap}>
      <div className={styles.card}>
        <div className={styles.head}>
          <span className={styles.title}>Try a transaction</span>
          <span className={styles.sub}>
            Score one the system has never seen, and see how it is judged
          </span>
        </div>

        <div className={styles.buttons}>
          {PRESETS.map((p) => (
            <div key={p.key} className={styles.slot}>
              <div className={styles.tip}>
                <InfoTip
                  iconOnly
                  label={p.label}
                  title={p.label}
                  body={
                    <>
                      <ul className={styles.whyList}>
                        {p.why.map((w) => (
                          <li key={w}>{w}</li>
                        ))}
                      </ul>
                      <p className={styles.look}>Look at: {p.look}</p>
                    </>
                  }
                />
              </div>
              <button
                type='button'
                className={`${styles.preset} ${active === p.key ? styles.presetActive : ""}`}
                aria-pressed={active === p.key}
                disabled={pending !== null}
                onClick={() => run(p)}
              >
                <span className={styles.presetLabel}>
                  {pending === p.key ? "Scoring…" : p.label}
                </span>
                <span className={styles.presetNote}>{p.note}</span>
              </button>
            </div>
          ))}
        </div>

        {error && <div className={styles.error}>{error}</div>}
      </div>
    </div>
  );
}
