# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import unittest

import pandas as pd
from analysis import extract_recommendation
from chat import context_summary
from data import get_technical_indicators, validate_symbol


class CoreTests(unittest.TestCase):
    def test_symbols_are_validated(self):
        self.assertTrue(validate_symbol("DUMMY"))
        self.assertTrue(validate_symbol("DUMMY.A"))
        self.assertFalse(validate_symbol("dummy"))
        self.assertFalse(validate_symbol("DUMMY;DROP"))

    def test_indicators_handle_normal_data(self):
        index = pd.date_range("2026-01-01", periods=35, freq="D")
        close = pd.Series(range(100, 135), index=index, dtype=float)
        data = pd.DataFrame(
            {
                "Close": close,
                "Low": close - 1,
                "High": close + 1,
                "Volume": 1000,
            }
        )
        indicators = get_technical_indicators(data)
        self.assertIn("sma", indicators)
        self.assertIn("momentum", indicators)
        self.assertIn("price_vs_sma", indicators)

    def test_recommendation_is_extracted(self):
        self.assertEqual(
            extract_recommendation("RECOMMENDATION FOR DUMMY — Moderate INVESTOR: BUY"),
            "BUY",
        )

    def test_chat_context_is_explicit(self):
        summary = context_summary(
            {
                "symbols": ["DUMMY"],
                "start_date": "2026-01-01",
                "end_date": "2026-02-01",
                "investor_type": "Moderate",
            }
        )
        self.assertIn("DUMMY", summary)
        self.assertIn("Moderate", summary)


if __name__ == "__main__":
    unittest.main()
