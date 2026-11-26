# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import logging
from datetime import datetime, timedelta

import gradio as gr
from analysis import analyze_stock
from chat import chat_reply, clear_chat
from data import validate_symbol

LOGGER = logging.getLogger("financial_stock_intelligence.ui")

CUSTOM_CSS = """
:root {
    --brand-teal: #00c2de;
    --brand-teal-dark: #00a6bd;
    --brand-navy: #f4f8fa;
    --brand-surface: #000000;
    --brand-panel: #0b1116;
    --brand-input: #111a21;
    --brand-border: #26343c;
    --brand-muted: #a9bac2;
    --brand-focus: #66e7f5;
    --brand-gray: #b9b9b9;
    color-scheme: dark;
}
* { font-family: Arial, "Helvetica Neue", Helvetica, -apple-system, "Segoe UI", Roboto, sans-serif !important; }
html, body, #root, .gradio-container, .gradio-container > .main {
    background: var(--brand-surface) !important;
    color: var(--brand-navy) !important;
}
html, body, #root, gradio-app, .app {
    background: #000000 !important;
    min-height: 100% !important;
}
.gradio-container {
    max-width: 1440px !important; margin: auto !important; padding: 24px 52px !important;
    box-sizing: border-box !important;
}
.brand-header {
    align-items: center; background: var(--brand-surface); border: 1px solid var(--brand-border);
    border-radius: 14px; display: flex; justify-content: flex-start;
    margin: 0 -12px 26px; padding: 22px 32px;
}
.brand-heading { align-items: center; display: flex; gap: 28px; }
.brand-logo {
    align-items: center;
    display: flex;
    flex: 0 0 auto;
    flex-direction: column;
    gap: 5px;
}
.brand-divider {
    align-self: stretch;
    background: var(--brand-border);
    flex: 0 0 1px;
    width: 1px;
}
.brand-title {
    align-items: flex-start;
    display: flex;
    flex-direction: column;
    gap: 1px;
    text-align: left;
}
.brand-description {
    color: var(--brand-gray) !important;
    font-size: .8125rem;
    font-weight: 400;
    letter-spacing: .01em;
    line-height: 1.3;
    margin: 0;
}
.brand-header h1 {
    color: var(--brand-navy) !important; font-size: clamp(1.7rem, 3vw, 2.4rem);
    line-height: 1.15 !important; margin: 0 !important; padding: 0 !important;
}
.brand-subtitle { color: var(--brand-gray) !important; font-size: .5625rem; font-weight: 700; letter-spacing: .1em; text-align: center; }
.brand-header img { height: 34px; width: auto; }
.gradio-container .panel { background: var(--brand-panel) !important; border: 1px solid var(--brand-border) !important; border-radius: 12px; padding: 18px; color: var(--brand-navy) !important; }
.panel h2, .panel h3, .gradio-container label, .gradio-container .prose { color: var(--brand-navy) !important; }
.gradio-container h2, .gradio-container h3, .gradio-container h4,
.gradio-container p, .gradio-container .prose p, .gradio-container .label-wrap {
    color: var(--brand-navy) !important;
}
.workspace-row .panel h3,
.workspace-row .panel .prose h3 {
    color: var(--brand-navy) !important;
}
.analysis-output .prose { font-size: .7rem !important; line-height: 1.45 !important; }
.analysis-output .prose h1,
.analysis-output .prose h2,
.analysis-output .prose h3,
.analysis-output .prose h4 {
    font-size: .82rem !important;
}
.analysis-output {
    background: var(--brand-input) !important;
    border: 1px solid var(--brand-border) !important;
    border-radius: 8px !important;
    flex: 1 1 auto !important;
    height: auto !important;
    min-height: 0 !important;
    overflow-y: auto !important;
    padding: 12px 14px 12px 6px !important;
}
.analysis-output .prose {
    background: transparent !important;
    border: 0 !important;
    box-shadow: none !important;
    margin: 0 !important;
    padding: 0 !important;
}
.analysis-status-bar {
    align-items: center;
    background: transparent !important;
    border: 0 !important;
    border-radius: 6px;
    color: var(--brand-navy);
    display: flex;
    font-size: .78rem;
    justify-content: center;
    height: calc(100% - 84px);
    left: 0;
    margin: 0;
    min-height: 540px;
    overflow: hidden;
    padding: 4px 10px;
    position: absolute;
    right: 0;
    top: 84px;
    z-index: 10;
}
.analysis-status-bar.is-running {
    background: transparent !important;
    border-color: transparent !important;
    gap: 10px;
}
.analysis-spinner {
    animation: analysis-spinner-spin .8s linear infinite;
    border: 3px solid rgba(244, 248, 250, .35);
    border-radius: 50%;
    border-top-color: var(--brand-teal);
    display: inline-block;
    height: 22px;
    width: 22px;
}
@keyframes analysis-status-shimmer {
    from { background-position: 200% 0; }
    to { background-position: -200% 0; }
}
@keyframes analysis-spinner-spin {
    to { transform: rotate(360deg); }
}
input, textarea, select { background: var(--brand-input) !important; border-color: var(--brand-border) !important; color: var(--brand-navy) !important; }
select, .gradio-container [role="combobox"] { font-size: 1rem !important; min-height: 48px !important; }
input::placeholder, textarea::placeholder { color: var(--brand-muted) !important; opacity: 1 !important; }
button, .gradio-container button { color: var(--brand-navy) !important; }
button.primary { background: var(--brand-teal-dark) !important; border-color: var(--brand-teal-dark) !important; }
button.primary, button.primary span { color: white !important; }
button.primary:hover { background: var(--brand-teal) !important; border-color: var(--brand-teal) !important; }
button:focus-visible, input:focus-visible, textarea:focus-visible, select:focus-visible {
    border-color: var(--brand-focus) !important; box-shadow: 0 0 0 3px rgba(0, 95, 204, .25) !important;
}
.context-label { background: #102a31 !important; border-left: 4px solid var(--brand-teal); color: var(--brand-navy) !important; padding: 10px 12px; }
.disclaimer { color: var(--brand-muted) !important; font-size: .9rem; }
.gradio-container .tabs, .gradio-container .tabitem { background: var(--brand-surface) !important; }
.gradio-container [role="tab"] {
    background: transparent !important;
    border: 0 !important;
    box-shadow: none !important;
    color: var(--brand-muted) !important;
    flex: 0 0 auto !important;
    font-size: .76rem !important;
    line-height: 1.25 !important;
    max-width: none !important;
    min-width: 0 !important;
    outline: none !important;
    overflow-wrap: anywhere !important;
    padding-left: 12px !important;
    padding-right: 12px !important;
    text-align: center !important;
    white-space: normal !important;
}
.gradio-container .tab-nav {
    display: flex !important;
    justify-content: flex-start !important;
    width: 100% !important;
}
.gradio-container [role="tab"][aria-selected="true"],
.gradio-container [role="tab"][aria-selected="true"] span {
    color: var(--brand-teal) !important;
}
/* Single underline: Gradio's own ::after element, identical whether or not the tab has focus. */
.gradio-container [role="tab"][aria-selected="true"]::after {
    animation: none !important;
    background: var(--brand-teal) !important;
    border: 0 !important;
    height: 3px !important;
    left: 0 !important;
    transform: none !important;
    width: 100% !important;
}
.gradio-container .tabitem, .gradio-container .tabitem.selected {
    border: 0 !important;
    box-shadow: none !important;
    outline: none !important;
}
.gradio-container .wrap, .gradio-container .block { border-color: var(--brand-border) !important; }
.chart-output, .chart-output > div, .chart-output .plot-container {
    width: 100% !important;
}
.chart-output {
    flex: 1 1 auto !important;
    min-height: 0 !important;
}
.chart-output > div,
.chart-output .plot-container {
    height: 100% !important;
    min-height: 0 !important;
}
.chart-output .js-plotly-plot,
.chart-output .plotly,
.chart-output .plotly-graph-div,
.chart-output .svg-container {
    width: 100% !important;
}
.results-panel {
    flex-wrap: nowrap !important;
    height: 0 !important;
    min-height: 100% !important;
    position: relative !important;
}
.results-panel > .tabs {
    display: flex !important;
    flex: 1 1 0 !important;
    flex-direction: column !important;
    min-height: 0 !important;
}
.results-panel > .tabs > .tabitem {
    flex: 1 1 0 !important;
    flex-direction: column !important;
    min-height: 0 !important;
}
.results-panel > .tabs > .tabitem[style*="display: none"] { display: none !important; }
.results-panel > .tabs > .tabitem > .column {
    flex: 1 1 auto !important;
    min-height: 0 !important;
}
.ticker-list {
    margin: 0 0 10px !important;
}
.ticker-list label {
    color: var(--brand-muted) !important;
    font-size: .72rem !important;
}
.ticker-selector .wrap,
.ticker-selector .wrap-inner,
.ticker-selector [role="combobox"] {
    background: var(--brand-input) !important;
    border-color: var(--brand-border) !important;
    font-size: .68rem !important;
    min-height: 40px !important;
}
.analysis-status-host {
    height: 0 !important;
    left: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
    position: absolute !important;
    right: 0 !important;
    top: 0 !important;
    width: 100% !important;
    z-index: 10 !important;
}
.workspace-row {
    align-items: stretch !important;
    gap: 18px !important;
    display: grid !important;
    grid-template-columns: minmax(0, 1fr) minmax(0, 3fr) !important;
}
.workspace-row > .panel {
    min-width: 0 !important;
    width: auto !important;
}
.chat-guidance {
    padding: 0 !important;
}
.chat-workspace {
    margin-top: 22px !important;
    min-width: 0 !important;
    max-width: 100% !important;
    overflow-x: hidden !important;
    width: 100% !important;
    max-width: none !important;
    flex: 1 1 100% !important;
    align-self: stretch !important;
}
.chat-workspace > .block,
.chat-workspace .gradio-chatbot {
    min-width: 0 !important;
    max-width: 100% !important;
    width: 100% !important;
}
.chat-window,
.chat-window > div,
.chat-window .wrap {
    box-sizing: border-box !important;
    max-width: 100% !important;
    min-width: 0 !important;
    width: 100% !important;
}
.chat-workspace > .chat-title {
    margin: 0 0 12px !important;
}
.investor-profile .wrap {
    background: var(--brand-input) !important;
    border: 1px solid var(--brand-border) !important;
    border-radius: 8px !important;
    padding: 0 !important;
}
.investor-profile .wrap-inner {
    padding: 0 !important;
}
.investor-profile .secondary-wrap {
    padding: 0 !important;
}
.investor-profile [role="combobox"] {
    margin: 0 !important;
    min-height: 40px !important;
    height: 40px !important;
    padding: 0 12px !important;
    font-size: .75rem !important;
    width: 100% !important;
}
.investor-profile input,
.investor-profile .wrap,
.investor-profile .wrap-inner {
    font-size: .68rem !important;
}
@media (max-width: 640px) {
    .workspace-row {
        display: flex !important;
        flex-wrap: wrap !important;
    }
    .results-panel { height: auto !important; min-height: 0 !important; }
    .analysis-output { height: 540px !important; flex: none !important; }
    .chart-output, .chart-output > div, .chart-output .plot-container { height: 540px !important; flex: none !important; }
}
.gradio-container footer { display: none !important; }
"""


# Gradio follows the browser's light/dark preference. The blueprint is designed for a dark UI, so pin the
# "dark" class on <html> and <body> and put it back if Gradio's own theme detection removes it.
FORCE_DARK_JS = """
() => {
    const pin = () => {
        for (const el of [document.documentElement, document.body]) {
            if (el && !el.classList.contains("dark")) el.classList.add("dark");
        }
    };
    pin();
    const observer = new MutationObserver(pin);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    observer.observe(document.body, { attributes: true, attributeFilter: ["class"] });
}
"""
# Plotly only redraws on window resize events, so a chart rendered while its tab was hidden (or before the layout
# settled) keeps a stale size and has to be fixed with the "Autoscale" button. Resize it whenever its box changes size
# and whenever Gradio redraws it at a size that does not match its box.
PLOT_RESIZE_JS = """
() => {
    const sync = (box) => {
        if (!box.clientWidth || !box.clientHeight) return;
        for (const plot of box.querySelectorAll(".js-plotly-plot")) {
            const drawing = plot.querySelector(".main-svg");
            const stale = !drawing
                || Math.abs(drawing.clientWidth - plot.clientWidth) > 2
                || Math.abs(drawing.clientHeight - plot.clientHeight) > 2;
            if (!stale) continue;
            if (window.Plotly) window.Plotly.Plots.resize(plot);
            else window.dispatchEvent(new Event("resize"));
        }
    };
    const timers = new WeakMap();
    const schedule = (box) => {
        clearTimeout(timers.get(box));
        timers.set(box, setTimeout(() => sync(box), 100));
    };
    const resizeObserver = new ResizeObserver((entries) => entries.forEach((entry) => schedule(entry.target)));
    const watched = new WeakSet();
    const watch = () => document.querySelectorAll(".chart-output").forEach((box) => {
        if (watched.has(box)) return;
        watched.add(box);
        resizeObserver.observe(box);
        new MutationObserver(() => schedule(box)).observe(box, { childList: true, subtree: true });
    });
    watch();
    new MutationObserver(watch).observe(document.body, { childList: true, subtree: true });
}
"""

# Same idea as FORCE_DARK_JS, but injected into <head> so the dark theme applies before the first paint (no light flash).
FORCE_DARK_HEAD = """
<script>
(function () {
    var pin = function () {
        var targets = [document.documentElement, document.body];
        for (var i = 0; i < targets.length; i++) {
            if (targets[i] && !targets[i].classList.contains("dark")) targets[i].classList.add("dark");
        }
    };
    pin();
    var options = { attributes: true, attributeFilter: ["class"] };
    new MutationObserver(pin).observe(document.documentElement, options);
    document.addEventListener("DOMContentLoaded", function () {
        pin();
        new MutationObserver(pin).observe(document.body, options);
    });
})();
</script>
"""


def select_ticker_analysis(symbol, analyses):
    selected = (analyses or {}).get(symbol)
    if not selected:
        return gr.skip(), gr.skip(), gr.skip()
    return selected["analysis"], selected["plot"], selected["context"]


def run_analysis(symbols, start_date, end_date, investor_type, progress=gr.Progress()):
    symbol_list = [symbol.strip().upper() for symbol in (symbols or "").split(",") if symbol.strip()]
    if not start_date or not end_date:
        return (
            "",
            None,
            {},
            [],
            "",
            gr.HTML(
                value='<div class="analysis-status-bar">Enter both a start date and an end date.</div>',
                visible=True,
            ),
            gr.Dropdown(choices=[], value=None),
            {},
        )
    if not symbol_list:
        return (
            "",
            None,
            {},
            [],
            "",
            gr.HTML(
                value='<div class="analysis-status-bar">Error: Enter at least one stock symbol.</div>',
                visible=True,
            ),
            gr.Dropdown(choices=[], value=None),
            {},
        )
    invalid = [symbol for symbol in symbol_list if not validate_symbol(symbol)]
    if invalid:
        return (
            "",
            None,
            {},
            [],
            "",
            gr.HTML(
                value=f'<div class="analysis-status-bar">Error: Unsupported stock symbol format: {", ".join(invalid)}</div>',
                visible=True,
            ),
            gr.Dropdown(choices=[], value=None),
            {},
        )

    results = []
    total = len(symbol_list)
    for index, symbol in enumerate(symbol_list):

        def symbol_progress(value, desc=None, **kwargs):
            description = desc or kwargs.get("description", "")
            progress((index + value) / total, desc=description)

        results.append(analyze_stock(symbol, start_date, end_date, investor_type, symbol_progress))
    analyses = {}
    for item in results:
        cleaned_analysis = "\n".join(
            line for line in item["analysis"].splitlines() if line.strip() not in {"---", "***", "___"}
        )
        analyses[item["symbol"]] = {
            "analysis": f"### {item['symbol']} · {investor_type} investor\n\n{cleaned_analysis}",
            "plot": item["plot"],
            "context": item["context"],
        }
    ticker_choices = list(analyses)
    selected = analyses[ticker_choices[0]]
    return (
        selected["analysis"],
        selected["plot"],
        selected["context"],
        [],
        "",
        gr.HTML(value="", visible=False),
        gr.Dropdown(choices=ticker_choices, value=ticker_choices[0]),
        analyses,
    )


def create_interface():
    with gr.Blocks(title="Financial Stock Intelligence") as interface:
        context_state = gr.State({})
        ticker_analysis_state = gr.State({})
        gr.HTML(
            """
            <header class="brand-header">
                <div class="brand-heading">
                    <div class="brand-logo">
                        <img src="/brand-logo.png" alt="AMD logo">
                        <div class="brand-subtitle">SOLUTION BLUEPRINTS</div>
                    </div>
                    <span class="brand-divider" aria-hidden="true"></span>
                    <div class="brand-title">
                        <h1>Financial Stock Intelligence</h1>
                        <div class="brand-description">
                            Add a ticker, run the analysis, and view the generated reports and plots.
                        </div>
                    </div>
                </div>
            </header>
            """
        )
        with gr.Row(elem_classes=["workspace-row"]):
            with gr.Column(scale=1, elem_classes=["panel"]):
                gr.Markdown("### Analysis Configuration")
                symbols_input = gr.Textbox(
                    label="Stock symbols",
                    placeholder="......",
                    info="Enter one or more comma-separated symbols.",
                )
                start_date_input = gr.DateTime(
                    label="Start date",
                    value=(datetime.today() - timedelta(weeks=52)).strftime("%Y-%m-%d"),
                    include_time=False,
                    type="string",
                )
                end_date_input = gr.DateTime(
                    label="End date",
                    value=datetime.today().strftime("%Y-%m-%d"),
                    include_time=False,
                    type="string",
                )
                investor_type_input = gr.Dropdown(
                    choices=["Conservative", "Moderate", "Aggressive", "Day Trader"],
                    label="Investor profile",
                    value="Moderate",
                    info="Tailors the analysis perspective.",
                    elem_classes=["investor-profile"],
                )
                analyze_btn = gr.Button("Analyze stocks", variant="primary", size="lg")
                ticker_selector = gr.Dropdown(
                    choices=[],
                    value=None,
                    label="Choose symbol",
                    info="Run the analysis and select the symbol you want to view.",
                    elem_classes=["investor-profile", "ticker-selector"],
                )
            with gr.Column(scale=3, elem_classes=["panel", "results-panel"]):
                gr.Markdown("### Analysis Results")
                analysis_status_bar = gr.HTML("", elem_classes=["analysis-status-host"])
                with gr.Tabs():
                    with gr.Tab("AI Technical Analysis"):
                        ai_analysis_output = gr.Markdown(
                            label="Financial analysis",
                            value="*Your analysis will appear here.*",
                            buttons=["copy"],
                            elem_classes=["analysis-output"],
                        )
                    with gr.Tab("Stock Charts & Price Analysis"):
                        chart_output = gr.Plot(
                            label="Stock price analysis",
                            show_label=False,
                            elem_classes=["chart-output"],
                        )
        with gr.Column(elem_classes=["chat-workspace"]):
            gr.Markdown("### Chat about the financials", elem_classes=["chat-title"])
            chat_history = gr.Chatbot(
                label="Ask about the active financial context",
                height=420,
                elem_classes=["chat-window"],
            )
            chat_input = gr.Textbox(
                label="Question",
                placeholder="Ask about the analysis, data, risks, or assumptions.",
                lines=2,
            )
            with gr.Row():
                chat_send = gr.Button("Send", variant="primary", scale=1)
                chat_clear = gr.Button("Clear chat", scale=1)
        gr.HTML(f"<style>{CUSTOM_CSS}</style>")
        interface.load(fn=None, js=FORCE_DARK_JS)
        interface.load(fn=None, js=PLOT_RESIZE_JS)

        analysis_chain = (
            analyze_btn.click(
                lambda: (
                    gr.Button(interactive=False),
                    gr.HTML(
                        value=(
                            '<div class="analysis-status-bar is-running">'
                            '<span class="analysis-spinner" aria-hidden="true"></span>'
                            "<span>Analyzing stocks…</span>"
                            "</div>"
                        ),
                        visible=True,
                    ),
                    "",
                    None,
                    gr.Dropdown(choices=[], value=None),
                    {},
                ),
                outputs=[
                    analyze_btn,
                    analysis_status_bar,
                    ai_analysis_output,
                    chart_output,
                    ticker_selector,
                    ticker_analysis_state,
                ],
                queue=False,
                show_progress="hidden",
            )
            .then(
                run_analysis,
                inputs=[symbols_input, start_date_input, end_date_input, investor_type_input],
                outputs=[
                    ai_analysis_output,
                    chart_output,
                    context_state,
                    chat_history,
                    chat_input,
                    analysis_status_bar,
                    ticker_selector,
                    ticker_analysis_state,
                ],
                concurrency_limit=1,
                show_progress="hidden",
            )
            .then(lambda: gr.Button(interactive=True), outputs=analyze_btn, queue=False)
        )
        analysis_chain.failure(
            lambda: (
                gr.Button(interactive=True),
                gr.HTML(
                    value='<div class="analysis-status-bar">Analysis failed. Please try again.</div>',
                    visible=True,
                ),
            ),
            outputs=[analyze_btn, analysis_status_bar],
            queue=False,
        )
        ticker_selector.input(
            select_ticker_analysis,
            inputs=[ticker_selector, ticker_analysis_state],
            outputs=[ai_analysis_output, chart_output, context_state],
            queue=False,
        )

        chat_chain = (
            chat_send.click(
                lambda: gr.Button(interactive=False),
                outputs=chat_send,
                queue=True,
            )
            .then(
                chat_reply,
                inputs=[chat_input, chat_history, context_state],
                outputs=[chat_input, chat_history],
                concurrency_limit=1,
            )
            .then(
                lambda: gr.Button(interactive=True),
                outputs=chat_send,
                queue=True,
            )
        )
        chat_chain.failure(lambda: gr.Button(interactive=True), outputs=chat_send, queue=False)
        chat_input.submit(
            chat_reply,
            inputs=[chat_input, chat_history, context_state],
            outputs=[chat_input, chat_history],
            concurrency_limit=1,
        )
        chat_clear.click(
            clear_chat,
            outputs=[chat_history, chat_input],
            queue=False,
        )
    return interface
