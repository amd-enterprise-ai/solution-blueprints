# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import os

import gradio as gr

bot_title = os.getenv("BOT_TITLE", "AMD Inference Microservice")

_teal = gr.themes.Color(
    c50="#e6fafd",
    c100="#b3f0f8",
    c200="#80e5f3",
    c300="#4ddaee",
    c400="#1acfe9",
    c500="#00c2de",
    c600="#00a8c0",
    c700="#008fa3",
    c800="#007585",
    c900="#005c68",
    c950="#004a55",
)
theme = gr.themes.Default(primary_hue=_teal)
css = """
footer { display: none !important; }

:root {
    --color-accent: #00c2de !important;
    --color-accent-soft: rgba(0, 194, 222, 0.15) !important;
}

#chatbot {
    height: auto !important;
    min-height: unset !important;
}

#chatbot .bubble-wrap {
    height: auto !important;
    min-height: 80px !important;
    max-height: 65vh !important;
    overflow-y: auto !important;
}

#chatbot > div,
#chatbot > div > div {
    height: auto !important;
    min-height: unset !important;
    flex: none !important;
}

button.primary {
    background: #00c2de !important;
    color: white !important;
    border: none !important;
    border-radius: 6px !important;
    padding: 10px 20px !important;
}

button.primary:hover {
    background: #00788e !important;
}
"""
header = f"""<div style="text-align:center;padding:20px;"><h1 style="color:#00c2de;">{bot_title}</h1><p style="color:#666;">Powered by AMD ROCm</p></div>"""
