# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import os
from pathlib import Path

import gradio as gr
import uvicorn
from analysis import readiness_check
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fsi_ui import FORCE_DARK_HEAD, create_interface
from observability import configure_logging

configure_logging()
iface = create_interface().queue()
app = FastAPI(title="Financial Stock Intelligence API")


@app.get("/healthz")
def health_check():
    status, code = readiness_check()
    is_ready = code == 200
    payload = {
        "status": "ready" if is_ready else "not_ready",
        "llm_status": status,
        "llm_status_code": code,
    }
    return JSONResponse(content=payload, status_code=200 if is_ready else 503)


def brand_logo_path() -> Path:
    """Header logo image. Beside the source in the pod, under branding/ when run from the chart."""
    source_dir = Path(__file__).resolve().parent
    mounted = source_dir / "AMD_E_Wh_RGB.png"
    packaged = source_dir.parent / "branding" / "AMD_E_Wh_RGB.png"
    return mounted if mounted.is_file() else packaged


@app.get("/brand-logo.png")
def brand_logo():
    return FileResponse(brand_logo_path(), media_type="image/png")


app = gr.mount_gradio_app(app, iface, path="", head=FORCE_DARK_HEAD)


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.environ.get("GRADIO_SERVER_PORT", 7860)),
        proxy_headers=True,
    )
