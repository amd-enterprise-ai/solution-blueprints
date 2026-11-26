# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import plotly.graph_objects as go
from plotly.subplots import make_subplots

TEAL = "#00C2DE"
NAVY = "#142033"
ORANGE = "#C1A968"


def plot_stock_data(data, symbol, recommendation="UNCLEAR"):
    figure = go.Figure()
    figure.add_trace(go.Scatter(x=data.index, y=data["Close"], name="Close price", line={"color": TEAL, "width": 2}))
    if "Low" in data and "High" in data:
        figure.add_trace(
            go.Scatter(
                x=list(data.index) + list(data.index[::-1]),
                y=list(data["High"]) + list(data["Low"][::-1]),
                fill="toself",
                fillcolor="rgba(0, 194, 222, 0.12)",
                line={"color": "rgba(0, 194, 222, 0)"},
                name="Daily range",
            )
        )
    if len(data) >= 20:
        figure.add_trace(
            go.Scatter(
                x=data.index,
                y=data["Close"].rolling(window=20).mean(),
                name="20-day SMA",
                line={"color": ORANGE},
            )
        )
    figure.update_layout(
        title=f"{symbol} price analysis — model recommendation: {recommendation}",
        xaxis_title="Date",
        yaxis_title="Price",
        template="plotly_white",
        width=None,
        font={"color": NAVY},
        hovermode="x unified",
        legend={"orientation": "h"},
        margin={"l": 60, "r": 30, "t": 70, "b": 50},
    )
    return figure


def plot_multiple_stocks(results):
    figure = make_subplots(
        rows=max(len(results), 1),
        cols=1,
        shared_xaxes=False,
        vertical_spacing=0.08,
        subplot_titles=[
            f"{item['symbol']} price analysis — model recommendation: {item['recommendation']}" for item in results
        ],
    )
    for index, result in enumerate(results):
        data = result["data"]
        row = index + 1
        figure.add_trace(
            go.Scatter(
                x=data.index,
                y=data["Close"],
                name="Close price",
                line={"color": TEAL},
                showlegend=index == 0,
            ),
            row=row,
            col=1,
        )
        if "Low" in data and "High" in data:
            figure.add_trace(
                go.Scatter(
                    x=list(data.index) + list(data.index[::-1]),
                    y=list(data["High"]) + list(data["Low"][::-1]),
                    fill="toself",
                    fillcolor="rgba(0, 194, 222, 0.12)",
                    line={"color": "rgba(0, 194, 222, 0)"},
                    name="Daily range",
                    showlegend=False,
                ),
                row=row,
                col=1,
            )
        if len(data) >= 20:
            figure.add_trace(
                go.Scatter(
                    x=data.index,
                    y=data["Close"].rolling(window=20).mean(),
                    name="20-day SMA",
                    line={"color": ORANGE},
                    showlegend=index == 0,
                ),
                row=row,
                col=1,
            )
        figure.update_yaxes(title_text="Price", row=row, col=1)
    figure.update_xaxes(title_text="Date", row=len(results), col=1)
    figure.update_layout(
        height=max(420, 300 * len(results)),
        template="plotly_white",
        width=None,
        font={"color": NAVY},
        hovermode="x unified",
        margin={"l": 60, "r": 30, "t": 70, "b": 50},
    )
    return figure
