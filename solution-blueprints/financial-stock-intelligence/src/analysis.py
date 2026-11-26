# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import logging
import math
import os
import re
import time
from numbers import Real

from charting import plot_stock_data
from data import (
    get_analyst_recommendations,
    get_news_headlines,
    get_stock_data,
    get_sustainability_analysis,
    get_technical_indicators,
)
from fsi_prompts import stock_analysis_prompt
from langchain.chat_models import init_chat_model
from observability import timed_operation, token_count

LOGGER = logging.getLogger("financial_stock_intelligence.analysis")
llm = None


def _progress(progress, value, description):
    if progress:
        try:
            progress(value, desc=description)
        except TypeError:
            # Keep compatibility with simple progress callbacks used by tests
            # and older Gradio integrations.
            progress(value, description)


def fmt_pct(value):
    if isinstance(value, Real) and not math.isnan(value):
        return f"{value * 100:.1f}%"
    return "N/A"


def fmt_ratio(value):
    if isinstance(value, Real) and not math.isnan(value):
        return f"{value:.2f}"
    return "N/A"


def readiness_check():
    try:
        import requests

        models_url = os.environ["LLM_API_BASE_URL"] + "/models"
        headers = {}
        if os.environ.get("LLM_API_KEY"):
            headers["Authorization"] = f"Bearer {os.environ['LLM_API_KEY']}"
        response = requests.get(models_url, headers=headers, timeout=2)
        if response.status_code == 200:
            return response.json()["data"][0]["id"], 200
        return response.reason, response.status_code
    except (requests.exceptions.RequestException, KeyError, IndexError, ValueError) as exc:
        LOGGER.warning("llm_readiness_failed error=%s", type(exc).__name__)
        return "Error", 0


def init_llm():
    global llm
    model_name, status_code = readiness_check()
    if status_code != 200:
        raise RuntimeError("The language model is not ready. Confirm that the AIM service is running.")
    llm = init_chat_model(
        model=os.environ.get("LLM_MODEL", model_name),
        model_provider="openai",
        base_url=os.environ["LLM_API_BASE_URL"],
        api_key=os.environ.get("LLM_API_KEY", "dummy"),
        temperature=0.3,
    )
    return llm


def get_llm():
    return llm or init_llm()


def extract_recommendation(analysis):
    patterns = [
        r"RECOMMENDATION FOR [^:]+:\s*(BUY|SELL|HOLD)",
        r"RECOMMENDATION:\s*(BUY|SELL|HOLD)",
        r"(BUY|SELL|HOLD)\s*(?:recommendation|decision|action)",
        r"My recommendation.*?is\s*(BUY|SELL|HOLD)",
        r"I recommend.*?(BUY|SELL|HOLD)",
    ]
    for pattern in patterns:
        match = re.search(pattern, analysis, re.IGNORECASE | re.DOTALL)
        if match:
            return match.group(1).upper()
    if re.search(r"(strong\s+buy|definitely\s+buy|recommend\s+buying)", analysis, re.IGNORECASE):
        return "BUY"
    if re.search(r"(strong\s+sell|definitely\s+sell|recommend\s+selling)", analysis, re.IGNORECASE):
        return "SELL"
    if re.search(r"(hold|maintain|keep|stay)", analysis, re.IGNORECASE):
        return "HOLD"
    return "UNCLEAR"


def _analysis_context(
    symbol, start_date, end_date, investor_type, info, indicators, recommendations, sustainability, news, analysis
):
    return {
        "symbols": [symbol],
        "start_date": start_date,
        "end_date": end_date,
        "investor_type": investor_type,
        "financial_data": {
            "company_name": info.get("shortName", symbol),
            "sector": info.get("sector", "N/A"),
            "industry": info.get("industry", "N/A"),
            "country": info.get("country", "N/A"),
            "market_cap": info.get("marketCap", "N/A"),
            "all_time_high": info.get("allTimeHigh", "N/A"),
            "all_time_low": info.get("allTimeLow", "N/A"),
            "beta": fmt_ratio(info.get("beta")),
            "revenue_growth": fmt_pct(info.get("revenueGrowth")),
            "profit_margin": fmt_pct(info.get("profitMargins")),
            "eps": fmt_ratio(info.get("trailingEps")),
            "pe_ratio": fmt_ratio(info.get("trailingPE")),
            "forward_pe": fmt_ratio(info.get("forwardPE")),
            "dividend_yield": info.get("dividendYield", "N/A"),
            "debt_to_equity": fmt_ratio(info.get("debtToEquity")),
            "roe": fmt_pct(info.get("returnOnEquity")),
            "roa": fmt_pct(info.get("returnOnAssets")),
            "current_ratio": fmt_ratio(info.get("currentRatio")),
            "indicators": indicators,
            "analyst_recommendations": recommendations,
            "sustainability": sustainability,
            "news": news,
        },
        "analysis": analysis,
    }


def analyze_stock(symbol, start_date, end_date, investor_type, progress=None):
    _progress(progress, 0.05, f"Retrieving market data for {symbol}")
    data, info = get_stock_data(symbol, start_date, end_date)
    if data.empty:
        return {
            "symbol": symbol,
            "analysis": f"No data is available for {symbol} in the selected date range.",
            "recommendation": "UNCLEAR",
            "plot": None,
            "performance_metrics": {},
            "context": {},
            "data": data,
        }

    actual_start = data.index[0].strftime("%Y-%m-%d")
    actual_end = data.index[-1].strftime("%Y-%m-%d")
    start_price = data["Close"].iloc[0]
    end_price = data["Close"].iloc[-1]

    _progress(progress, 0.25, f"Calculating indicators for {symbol}")
    indicators = get_technical_indicators(data)
    _progress(progress, 0.35, f"Retrieving news for {symbol}")
    news = get_news_headlines(symbol)
    recommendations = get_analyst_recommendations(symbol)
    sustainability = get_sustainability_analysis(symbol)
    prompt = stock_analysis_prompt.format(
        investor_type=investor_type,
        stock_symbol=symbol,
        company_name=info.get("shortName", symbol),
        sector=info.get("sector", "N/A"),
        industry=info.get("industry", "N/A"),
        country=info.get("country", "N/A"),
        start_date=actual_start,
        end_date=actual_end,
        start_price=f"{start_price:.2f}",
        end_price=f"{end_price:.2f}",
        market_cap=info.get("marketCap", "N/A"),
        all_time_high=info.get("allTimeHigh", "N/A"),
        all_time_low=info.get("allTimeLow", "N/A"),
        beta=fmt_ratio(info.get("beta")),
        revenue_growth=fmt_pct(info.get("revenueGrowth")),
        profit_margin=fmt_pct(info.get("profitMargins")),
        eps=fmt_ratio(info.get("trailingEps")),
        pe_ratio=fmt_ratio(info.get("trailingPE")),
        forward_pe=fmt_ratio(info.get("forwardPE")),
        dividend_yield=info.get("dividendYield", "N/A"),
        debt_to_equity=fmt_ratio(info.get("debtToEquity")),
        roe=fmt_pct(info.get("returnOnEquity")),
        roa=fmt_pct(info.get("returnOnAssets")),
        current_ratio=fmt_ratio(info.get("currentRatio")),
        sma=indicators.get("sma", "N/A"),
        rsi=indicators.get("rsi", "N/A"),
        momentum=indicators.get("momentum", "N/A"),
        price_vs_sma=indicators.get("price_vs_sma", "N/A"),
        avg_volume=indicators.get("avg_volume", "N/A"),
        volatility=indicators.get("volatility", "N/A"),
        low_price_target=info.get("targetLowPrice", "N/A"),
        mean_price_target=info.get("targetMeanPrice", "N/A"),
        median_price_target=info.get("targetMedianPrice", "N/A"),
        high_price_target=info.get("targetHighPrice", "N/A"),
        analyst_recommendations=recommendations,
        sustainability_str=sustainability,
        news_headlines=news,
    )
    _progress(progress, 0.55, f"Generating analysis for {symbol}")
    model_started = time.perf_counter()
    with timed_operation("model_analysis", symbol=symbol):
        response = get_llm().invoke(prompt)
    inference_time = time.perf_counter() - model_started
    response_tokens = token_count(response)
    LOGGER.info("model_analysis_tokens token_count=%d", response_tokens, extra={"symbol": symbol})
    analysis = response.content if isinstance(response.content, str) else str(response.content)
    recommendation = extract_recommendation(analysis)
    context = _analysis_context(
        symbol,
        actual_start,
        actual_end,
        investor_type,
        info,
        indicators,
        recommendations,
        sustainability,
        news,
        analysis,
    )
    return {
        "symbol": symbol,
        "analysis": analysis,
        "recommendation": recommendation,
        "plot": plot_stock_data(data, symbol, recommendation),
        "performance_metrics": {
            "inference_time": f"{inference_time:.2f} seconds",
            "token_count": response_tokens,
            "data_points": len(data),
        },
        "context": context,
        "data": data,
    }
