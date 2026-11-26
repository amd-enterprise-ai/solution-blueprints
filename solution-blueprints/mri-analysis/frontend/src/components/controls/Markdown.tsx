// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { ReactNode } from "react";

import styles from "./Markdown.module.css";

/**
 * Minimal Markdown renderer for the LLM's report.
 *
 * Builds React nodes rather than an HTML string, so model output cannot inject markup.
 */
interface MarkdownProps {
  children: string;
}

/* Longest delimiter first. `***x***` must beat `**x**`, which would otherwise match from
   the second asterisk and leave the outer pair as literal text; `**x**` must in turn beat
   `*x*`, which would read it as two empty emphases. Italic delimiters have to hug their
   text, or `2.5 * std * 2` reads as emphasis.
   Underscores are deliberately not supported: snake_case keys appear throughout the
   technical analysis, and `anomalous_pixel_percentage` would half-italicise. */
const INLINE = /(\*\*\*[^*]+\*\*\*|\*\*[^*]+\*\*|\*[^*\s](?:[^*\n]*[^*\s])?\*|`[^`]+`)/g;
const HEADING = /^(#{1,6})\s+(.*)$/;
const BULLET = /^\s*[-*]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const QUOTE = /^\s*>\s?(.*)$/;
const RULE = /^\s*(-{3,}|\*{3,}|_{3,})\s*$/;
const TABLE_ROW = /^\s*\|.*\|\s*$/;
/** The |---|:--:| line directly under a table's header row. */
const TABLE_DIVIDER = /^\s*\|(\s*:?-{1,}:?\s*\|)+\s*$/;

function renderInline(text: string): ReactNode[] {
  return text.split(INLINE).map((part, index) => {
    // Must be tested before "**", which also matches a "***" run.
    if (part.startsWith("***") && part.endsWith("***")) {
      return (
        <strong key={index}>
          <em>{part.slice(3, -3)}</em>
        </strong>
      );
    }
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={index}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`")) {
      return <code key={index}>{part.slice(1, -1)}</code>;
    }
    if (part.length > 2 && part.startsWith("*") && part.endsWith("*")) {
      return <em key={index}>{part.slice(1, -1)}</em>;
    }
    return part;
  });
}

function splitCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

export function Markdown({ children }: MarkdownProps) {
  const lines = children.split("\n");
  const blocks: ReactNode[] = [];

  let listItems: string[] = [];
  let listOrdered = false;
  let quoteLines: string[] = [];
  let paraLines: string[] = [];

  const flushList = () => {
    if (listItems.length === 0) return;
    const items = listItems.map((item, index) => <li key={index}>{renderInline(item)}</li>);
    blocks.push(
      listOrdered ? <ol key={blocks.length}>{items}</ol> : <ul key={blocks.length}>{items}</ul>,
    );
    listItems = [];
  };

  const flushQuote = () => {
    if (quoteLines.length === 0) return;
    blocks.push(
      <blockquote key={blocks.length}>{renderInline(quoteLines.join(" "))}</blockquote>,
    );
    quoteLines = [];
  };

  /**
   * Consecutive lines are one paragraph, as in Markdown proper. Rendering each line as
   * its own <p> broke any inline span the model wrapped across a line break — a
   * hard-wrapped *disclaimer* showed its asterisks instead of rendering italic.
   */
  const flushPara = () => {
    if (paraLines.length === 0) return;
    blocks.push(<p key={blocks.length}>{renderInline(paraLines.join(" "))}</p>);
    paraLines = [];
  };

  const flushAll = () => {
    flushList();
    flushQuote();
    flushPara();
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trimEnd();

    if (!line.trim()) {
      flushAll();
      continue;
    }

    // A cell row whose next line is the |---|---| divider.
    if (TABLE_ROW.test(line) && i + 1 < lines.length && TABLE_DIVIDER.test(lines[i + 1])) {
      flushAll();
      const headers = splitCells(line);
      const rows: string[][] = [];
      i += 2; // consume the header and the divider
      while (i < lines.length && TABLE_ROW.test(lines[i])) {
        rows.push(splitCells(lines[i]));
        i++;
      }
      i--; // the for-loop increment lands us on the first non-row line
      blocks.push(
        <table key={blocks.length} className={styles.table}>
          <thead>
            <tr>
              {headers.map((header, index) => (
                <th key={index}>{renderInline(header)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rowIndex) => (
              <tr key={rowIndex}>
                {headers.map((_, cellIndex) => (
                  <td key={cellIndex}>{renderInline(row[cellIndex] ?? "")}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>,
      );
      continue;
    }

    if (RULE.test(line)) {
      flushAll();
      blocks.push(<hr key={blocks.length} />);
      continue;
    }

    const heading = HEADING.exec(line);
    if (heading) {
      flushAll();
      const level = Math.min(heading[1].length + 1, 6);
      const Tag = `h${level}` as "h2" | "h3" | "h4" | "h5" | "h6";
      blocks.push(<Tag key={blocks.length}>{renderInline(heading[2])}</Tag>);
      continue;
    }

    const quote = QUOTE.exec(line);
    if (quote) {
      flushList();
      flushPara();
      quoteLines.push(quote[1]);
      continue;
    }

    const bullet = BULLET.exec(line);
    const numbered = NUMBERED.exec(line);
    if (bullet || numbered) {
      flushQuote();
      flushPara();
      const ordered = numbered !== null;
      if (listItems.length > 0 && listOrdered !== ordered) flushList();
      listOrdered = ordered;
      listItems.push((bullet ?? numbered)![1]);
      continue;
    }

    flushList();
    flushQuote();
    paraLines.push(line.trim());
  }
  flushAll();

  return <div className={styles.markdown}>{blocks}</div>;
}
