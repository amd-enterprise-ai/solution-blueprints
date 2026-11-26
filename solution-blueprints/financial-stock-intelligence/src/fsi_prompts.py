# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from textwrap import dedent

from langchain_core.prompts import PromptTemplate

stock_analysis_prompt = PromptTemplate(
    input_variables=[
        "investor_type",
        "stock_symbol",
        "company_name",
        "sector",
        "industry",
        "country",
        "start_date",
        "end_date",
        "start_price",
        "end_price",
        "market_cap",
        "all_time_high",
        "all_time_low",
        "beta",
        "revenue_growth",
        "profit_margin",
        "eps",
        "pe_ratio",
        "forward_pe",
        "dividend_yield",
        "debt_to_equity",
        "roe",
        "roa",
        "current_ratio",
        "sma",
        "rsi",
        "momentum",
        "price_vs_sma",
        "avg_volume",
        "volatility",
        "low_price_target",
        "mean_price_target",
        "median_price_target",
        "high_price_target",
        "analyst_recommendations",
        "sustainability_str",
        "news_headlines",
    ],
    template=dedent(
        """
        You are a financial analysis assistant. Use only the supplied data.
        Never invent missing metrics, sources, events, or values. If a metric is N/A
        or absent, say that it is unavailable. Distinguish observations from
        uncertainty and do not present a financial conclusion as certain.

        Stock Analysis Data:
        Stock Symbol: {stock_symbol}
        Company name: {company_name}
        Sector / Industry: {sector} / {industry}
        Country: {country}
        Date Range: {start_date} to {end_date}
        Starting Price: ${start_price}
        Ending Price: ${end_price}
        Investor Type: {investor_type}

        Fundamental Metrics:
        Market Cap: {market_cap}
        All time high: ${all_time_high}
        All time low: ${all_time_low}
        Beta (5Y Monthly): {beta}
        Revenue Growth (YoY): {revenue_growth}
        Profit Margin: {profit_margin}
        EPS: {eps}
        P/E Ratio (TTM): {pe_ratio}
        Forward P/E Ratio: {forward_pe}
        Dividend Yield: {dividend_yield}
        Debt-to-Equity: {debt_to_equity}
        ROE: {roe}
        ROA: {roa}
        Current Ratio: {current_ratio}

        Technical Indicators:
        SMA (20): {sma}
        RSI (14): {rsi}
        Price Momentum: {momentum}%
        Price vs SMA: {price_vs_sma}
        Average Volume (20d): {avg_volume}
        30-Day Volatility: {volatility}%

        Analyst Price Targets:
        Low: ${low_price_target}
        Mean: ${mean_price_target}
        Median: ${median_price_target}
        High: ${high_price_target}
        Analyst Recommendations Summary: {analyst_recommendations}
        ESG / Sustainability Scores: {sustainability_str}
        Recent News Headlines:
        {news_headlines}

        Provide a comprehensive analysis for a {investor_type} investor using exactly
        these headings and no additional headings:

        ### Comprehensive Analysis for {stock_symbol}
        **1. Technical Analysis:**
        **2. Fundamental Analysis:**
        **3. Market Sentiment & News Impact:**
        **4. Risk Assessment:**
        **5. Price Targets & Projections:**
        **6. Investment Strategy Recommendations:**

        End with:
        **RECOMMENDATION FOR {stock_symbol} — {investor_type} INVESTOR: [BUY/SELL/HOLD]**
        **Confidence Level:** [High / Medium / Low]
        """
    ),
)


CHAT_SYSTEM_PROMPT = dedent(
    """
    You are a financial analysis assistant answering follow-up questions about the
    supplied Financial Stock Intelligence context. Use only that context. Never
    invent missing metrics, prices, news, dates, or sources. Say when information
    is unavailable. Clearly distinguish facts, calculations, and uncertainty. Do
    not present an investment outcome as certain and remind the user that this is
    educational information rather than financial advice when discussing actions.
    """
)
