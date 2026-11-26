# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import logging
import re
from datetime import datetime, timedelta
from textwrap import dedent

import defusedxml.ElementTree as ET
import pandas as pd
import requests
import yfinance as yf
from observability import timed_operation
from pandas.errors import OutOfBoundsDatetime
from pytz.exceptions import NonExistentTimeError

LOGGER = logging.getLogger("financial_stock_intelligence.data")


def validate_symbol(symbol):
    return bool(symbol and symbol == symbol.strip().upper() and re.fullmatch(r"[A-Z0-9._-]{1,10}", symbol))


def get_stock_data(symbol, start_date, end_date):
    try:
        start = datetime.strptime(start_date, "%Y-%m-%d")
        end = datetime.strptime(end_date, "%Y-%m-%d")
        if start > end:
            raise ValueError("Start date must be before end date.")
        if end > datetime.today():
            raise ValueError("End date cannot be in the future.")
        with timed_operation("market_data", symbol=symbol):
            stock = yf.Ticker(symbol)
            data = stock.history(start=start, end=end + timedelta(days=1))
            data = data.loc[start_date:end_date]
            info = stock.info
        return data, info
    except (NonExistentTimeError, OutOfBoundsDatetime, ValueError) as exc:
        LOGGER.warning("market_data_invalid symbol=%s error=%s", symbol, type(exc).__name__)
        raise ValueError(
            "Start and end dates must be valid, with the start before the end and no future dates."
        ) from exc
    except Exception:
        LOGGER.exception("market_data_failed symbol=%s", symbol)
        return pd.DataFrame(), {}


def get_technical_indicators(data):
    indicators = {}
    if data.empty or "Close" not in data:
        return indicators

    close = data["Close"]
    try:
        sma = close.rolling(window=20).mean().iloc[-1]
        indicators["sma"] = f"{sma:.2f}"
    except (IndexError, TypeError, ValueError):
        sma = None

    try:
        delta = close.diff()
        roll_up = delta.clip(lower=0).rolling(14).mean()
        roll_down = (-delta.clip(upper=0)).rolling(14).mean()
        rsi = 100.0 - (100.0 / (1.0 + (roll_up / roll_down)))
        indicators["rsi"] = f"{rsi.iloc[-1]:.2f}"
    except (IndexError, TypeError, ValueError) as exc:
        LOGGER.debug("rsi_calculation_failed error=%s", type(exc).__name__)

    try:
        indicators["momentum"] = f"{((close.iloc[-1] - close.iloc[0]) / close.iloc[0]) * 100:.2f}"
    except (IndexError, TypeError, ValueError, ZeroDivisionError) as exc:
        LOGGER.debug("momentum_indicator_unavailable error=%s", type(exc).__name__)

    if sma is not None:
        try:
            difference = (close.iloc[-1] - sma) / sma * 100
            indicators["price_vs_sma"] = ("ABOVE" if difference > 0 else "BELOW") + f" by {abs(difference):.2f}%"
        except (IndexError, TypeError, ValueError, ZeroDivisionError) as exc:
            LOGGER.debug("Skipping price_vs_sma indicator due to invalid data: %s", type(exc).__name__)

    try:
        indicators["avg_volume"] = f'{data["Volume"].rolling(window=20).mean().iloc[-1]:.2f}'
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        LOGGER.debug("avg_volume_unavailable error=%s", type(exc).__name__)

    try:
        indicators["volatility"] = f"{close.pct_change().rolling(window=30).std().iloc[-1] * 100:.2f}"
    except (IndexError, TypeError, ValueError):
        LOGGER.debug("Failed to compute volatility indicator", exc_info=True)
    return indicators


def get_news_headlines(symbol, max_headlines=5):
    try:
        url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={symbol}&region=US&lang=en-US"
        with timed_operation("news_data", symbol=symbol):
            response = requests.get(
                url,
                timeout=10,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            response.raise_for_status()
            root = ET.fromstring(response.content)
        headlines = []
        for item in root.findall(".//item")[:max_headlines]:
            title = item.find("title")
            if title is not None and title.text:
                headlines.append(f"- {title.text}")
        return "\n".join(headlines) or "No recent headlines available"
    except Exception:
        LOGGER.exception("news_data_failed symbol=%s", symbol)
        return "No recent headlines available"


def get_analyst_recommendations(symbol):
    try:
        recommendations = yf.Ticker(symbol).recommendations.iloc[0]
        return dedent(
            f"""
            - Strong Buy: {recommendations.strongBuy}
            - Buy: {recommendations.buy}
            - Hold: {recommendations.hold}
            - Sell: {recommendations.sell}
            - Strong Sell: {recommendations.strongSell}
            """
        )
    except Exception:
        LOGGER.warning("analyst_recommendations_unavailable symbol=%s", symbol)
        return "No analyst recommendations available"


def get_sustainability_analysis(symbol):
    try:
        sustainability = yf.Ticker(symbol).sustainability.iloc[:, 0].to_dict()

        def fmt_score(value):
            return f"{value:.2f}" if isinstance(value, (int, float)) else "N/A"

        def fmt_peer_scores(value):
            if isinstance(value, dict):
                return ", ".join(f"{key}: {fmt_score(item)}" for key, item in value.items())
            return "N/A"

        return dedent(
            f"""
            - Total ESG Score: {fmt_score(sustainability.get("totalEsg"))} (peer scores: {fmt_peer_scores(sustainability.get("peerEsgScorePerformance"))})
            - Environmental Score: {fmt_score(sustainability.get("environmentScore"))} (peer scores: {fmt_peer_scores(sustainability.get("peerEnvironmentPerformance"))})
            - Social Score: {fmt_score(sustainability.get("socialScore"))} (peer scores: {fmt_peer_scores(sustainability.get("peerSocialPerformance"))})
            - Governance Score: {fmt_score(sustainability.get("governanceScore"))} (peer scores: {fmt_peer_scores(sustainability.get("peerGovernancePerformance"))})
            - Highest Controversy Level: {fmt_score(sustainability.get("highestControversy"))} (peer scores: {fmt_peer_scores(sustainability.get("peerHighestControversyPerformance"))})
            """
        )
    except Exception:
        LOGGER.warning("sustainability_unavailable symbol=%s", symbol)
        return "No sustainability data available"
