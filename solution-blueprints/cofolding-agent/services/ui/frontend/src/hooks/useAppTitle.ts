// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import { getGatewayInfo } from "../lib/api";

export const DEFAULT_TITLE = "Cofolding Agent";

/** The product title the gateway reports; the default until it answers or when it has none. */
export function useAppTitle(): string {
  const [title, setTitle] = useState(DEFAULT_TITLE);
  useEffect(() => {
    let cancelled = false;
    getGatewayInfo()
      .then((info) => {
        if (!cancelled && typeof info.title === "string" && info.title.trim()) setTitle(info.title);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);
  return title;
}
