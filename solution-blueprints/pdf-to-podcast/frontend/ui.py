# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import base64
import logging
import os
import re
import threading
from pathlib import Path

import gradio as gr

from .settings import (
    DEFAULT_VOICE_SPEAKER_1,
    DEFAULT_VOICE_SPEAKER_2,
    OUTPUT_DIR,
    UPLOAD_DIR,
    initialize_directories,
    setup_logging,
)
from .utils.file_utils import cleanup_files, clear_logs, copy_files_to_upload_dir, ensure_list, read_logs
from .utils.podcast_service import GenerationCancelled, PodcastService

setup_logging()
initialize_directories()

log = logging.getLogger(__name__)

# Gradio's `cancels=` cannot interrupt a sync handler's worker thread, so the
# running generation polls this per-session event and cancels the backend job.
_active_generations: dict[str, threading.Event] = {}

# The selected input tab decides the source; the other tab's content is ignored.
INPUT_MODE_PDF = "pdf"
INPUT_MODE_TEXT = "text"

# ── AMD logo ──────────────────────────────────────────────────────────────────
_logo_path = Path(__file__).parent / "AMD_E_Wh_RGB.png"
logo = "data:image/png;base64," + base64.b64encode(_logo_path.read_bytes()).decode()

# ── Example content ───────────────────────────────────────────────────────────
_EXAMPLES_DIR = Path(__file__).parent / "examples"

# ── Dark-mode JS ──────────────────────────────────────────────────────────────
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

    // Gradio 6.2.0 hard-codes WaveSurfer minPxPerSec=20, so audio longer than
    // ~45s becomes a hidden horizontal scroller and clicks only seek within the
    // visible window. WaveSurfer merges options via Object.assign, which hits
    // this setter; forcing 0 makes the whole track fit the player width.
    if (!Object.prototype.hasOwnProperty("minPxPerSec")) {
        Object.defineProperty(Object.prototype, "minPxPerSec", {
            configurable: true,
            get() { return undefined; },
            set() {
                Object.defineProperty(this, "minPxPerSec", {
                    get() { return 0; }, set() {}, enumerable: true, configurable: true,
                });
            },
        });
    }
}
"""

# ── Qwen3-TTS CustomVoice speakers ────────────────────────────────────────────
VOICE_OPTIONS = [
    "Vivian",
    "Serena",
    "Uncle_Fu",
    "Dylan",
    "Eric",
    "Ryan",
    "Aiden",
    "Ono_Anna",
    "Sohee",
]

# ── CSS ───────────────────────────────────────────────────────────────────────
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
    --desc-size: 12px;
    color-scheme: dark;
    /* Gradio checkbox selected state: keep neutral background, show selection via teal border only */
    --checkbox-label-background-color-selected: var(--brand-panel);
    --checkbox-label-border-color-selected: #00c2de;
    --checkbox-label-text-color-selected: var(--brand-navy);
    --checkbox-label-text-color: var(--brand-navy);
    /* Override Gradio primary palette → teal (focus rings, tabs, etc.) */
    --primary-50: #e6fafd;
    --primary-100: #ccf5fb;
    --primary-200: #99ebf7;
    --primary-300: #66e0f3;
    --primary-400: #33d6ef;
    --primary-500: #00c2de;
    --primary-600: #00a6bd;
    --primary-700: #008fa3;
    --primary-800: #007388;
    --primary-900: #00566e;
    --primary-950: #003a4a;
    --color-accent: #00c2de;
    --color-accent-soft: rgba(0, 194, 222, 0.12);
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
    max-width: 1440px !important;
    margin: auto !important;
    padding: 24px 52px !important;
    box-sizing: border-box !important;
}

/* ── Header ── */
.brand-header {
    align-items: center;
    background: var(--brand-surface);
    border: 1px solid var(--brand-border);
    border-radius: 14px;
    display: flex;
    justify-content: flex-start;
    margin: 0 -12px 26px;
    padding: 22px 32px;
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
    font-size: 13px;
    font-weight: 400;
    letter-spacing: .01em;
    line-height: 1.3;
    margin: 0;
}
.brand-header h1 {
    color: var(--brand-navy) !important;
    font-size: clamp(27.2px, 3vw, 38.4px);
    line-height: 1.15 !important;
    margin: 0 !important;
    padding: 0 !important;
}
.brand-subtitle {
    color: var(--brand-gray) !important;
    font-size: 9px;
    font-weight: 700;
    letter-spacing: .1em;
    text-align: center;
}
.brand-header img { height: 34px; width: auto; }

/* ── Panels ── */
.gradio-container .panel {
    background: var(--brand-panel) !important;
    border: 1px solid var(--brand-border) !important;
    border-radius: 12px;
    padding: 18px;
    color: var(--brand-navy) !important;
}
.panel h2, .panel h3, .gradio-container label, .gradio-container .prose { color: var(--brand-navy) !important; }
.gradio-container h2, .gradio-container h3, .gradio-container h4,
.gradio-container p, .gradio-container .prose p, .gradio-container .label-wrap {
    color: var(--brand-navy) !important;
}

/* ── Inputs (text/textarea/select only — not checkboxes) ── */
input:not([type="checkbox"]):not([type="radio"]), textarea, select {
    background: var(--brand-input) !important;
    border-color: var(--brand-border) !important;
    color: var(--brand-navy) !important;
}
input::placeholder, textarea::placeholder { color: var(--brand-muted) !important; opacity: 1 !important; }

/* ── Checkboxes ── */
input[type="checkbox"] {
    accent-color: #00c2de !important;
    cursor: pointer !important;
    pointer-events: auto !important;
}
.gradio-container .checkbox-group,
.gradio-container .checkbox-group label,
.gradio-container .checkbox-group span {
    cursor: pointer !important;
    pointer-events: auto !important;
}
/* Gradio 6 CheckboxGroup — keep neutral pill background, teal border shows selected state */
.gradio-container label.selected {
    background: var(--brand-panel) !important;
    border-color: #00c2de !important;
    color: var(--brand-navy) !important;
}
/* Checkbox square: Gradio hardcodes orange bg; override to teal ── */
.gradio-container input[type="checkbox"] {
    accent-color: #00c2de !important;
    background-color: var(--brand-input) !important;
    border-color: var(--brand-border) !important;
}
.gradio-container input[type="checkbox"]:checked {
    background-color: #00c2de !important;
    border-color: #00c2de !important;
}

/* ── Buttons ── */
button, .gradio-container button { color: var(--brand-navy) !important; }
button.primary { background: var(--brand-teal-dark) !important; border-color: var(--brand-teal-dark) !important; }
button.primary, button.primary span { color: white !important; }
button.primary:hover { background: var(--brand-teal) !important; border-color: var(--brand-teal) !important; }
button:focus-visible, input:focus-visible, textarea:focus-visible, select:focus-visible {
    border-color: var(--brand-focus) !important;
    box-shadow: 0 0 0 3px rgba(0, 95, 204, .25) !important;
}

/* ── Tabs ── */
.gradio-container .tabs, .gradio-container .tabitem { background: var(--brand-surface) !important; }
.gradio-container [role="tab"]:focus-visible {
    outline: 2px solid var(--brand-focus) !important;
    outline-offset: 3px;
}
.gradio-container [role="tab"] {
    background: transparent !important;
    border: 0 !important;
    box-shadow: none !important;
    color: var(--brand-muted) !important;
    flex: 0 0 auto !important;
    font-size: 13.44px !important;
    line-height: 1.25 !important;
    max-width: none !important;
    min-width: 0 !important;
    outline: none !important;
    padding-left: 14px !important;
    padding-right: 14px !important;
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

/* ── Upload PDF group: same background as Use example ── */
/* gr.Group drops elem_id, so target its styler wrapper by content */
.styler:has(> #upload-pdf-headers) {
    background: var(--block-background-fill) !important;
}
/* Header row: text padded via the row, blocks transparent ── */
#upload-pdf-headers {
    background: var(--block-background-fill) !important;
    gap: 12px !important;
    padding: 10px 12px 6px !important;
}
#upload-pdf-headers .block {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0 !important;
}
/* File row: outer padding from group edges; blocks styled like input boxes ── */
#upload-pdf-files {
    background: var(--block-background-fill) !important;
    gap: 12px !important;
    padding: 0 12px 12px !important;
}
#upload-pdf-files .block {
    background: var(--brand-input) !important;
    border: 1px solid var(--brand-border) !important;
    border-radius: 8px !important;
    box-shadow: none !important;
    padding: 0 !important;
}
#upload-pdf-files button {
    background: var(--brand-input) !important;
    border: none !important;
}

/* ── PDF upload: file upload drop zone height ── */

/* ── File upload drop zone height ── */
.gradio-container .file-preview,
.gradio-container .upload-btn {
    min-height: 160px !important;
}

/* ── Consistent description / info text ── */
.gradio-container .desc-text,
.gradio-container p.desc-text {
    color: var(--brand-muted) !important;
    font-size: 12px !important;
    line-height: 1.4 !important;
    margin: 4px 0 0 !important;
}
.gradio-container .info,
.gradio-container [data-testid="info"] {
    font-size: 12px !important;
    color: var(--brand-muted) !important;
}

/* ── Upload PDF and Use example text styles ── */
.file-col-title,
.document-textbox .label-wrap,
.document-textbox .label-wrap span {
    color: var(--brand-navy) !important;
    font-size: 14px !important;
    font-weight: 400 !important;
}
.file-col-info,
.document-textbox .info {
    color: var(--brand-muted) !important;
    font-size: 12px !important;
    font-weight: 400 !important;
}
.file-col-title { color: #e4e4e7 !important; }
.file-col-info { color: var(--brand-navy) !important; }
.file-col-title {
    display: block !important;
    line-height: 1.3 !important;
    margin-bottom: 3px !important;
}
.file-col-info {
    display: block !important;
    line-height: 1.4 !important;
    margin-bottom: 6px !important;
}

/* ── Voice accordion: label font to match description text ── */
#voice-settings-accordion .block .container > span:first-of-type,
#voice-settings-accordion .block .label-wrap,
#voice-settings-accordion .block .label-wrap span,
#voice-settings-accordion .block label,
#voice-settings-accordion .block label span {
    font-size: 12px !important;
    color: var(--brand-navy) !important;
    display: block !important;
    min-height: 38.4px !important;
}
.voice-field .label-wrap,
.voice-field .label-wrap * {
    color: var(--brand-navy) !important;
    font-size: 12px !important;
}

/* ── Output status (placeholder / spinner / error) ── */
.output-placeholder {
    align-items: center;
    background: var(--brand-input) !important;
    border: 1px solid var(--brand-border) !important;
    border-radius: 8px;
    color: var(--brand-muted) !important;
    display: flex;
    font-size: 14.08px;
    font-style: italic;
    justify-content: center;
    min-height: 160px;
    padding: 20px;
    text-align: center;
}
.output-spinner {
    align-items: center;
    display: flex;
    gap: 10px;
    color: var(--brand-navy);
    font-size: 12.16px;
    padding: 32px 0 8px;
    justify-content: center;
}
.output-spinner-wheel {
    animation: pod-spin .8s linear infinite;
    border: 3px solid rgba(244, 248, 250, .35);
    border-radius: 50%;
    border-top-color: var(--brand-teal);
    display: inline-block;
    height: 22px;
    width: 22px;
    flex-shrink: 0;
}
@keyframes pod-spin { to { transform: rotate(360deg); } }
.output-error {
    color: #ff6b6b !important;
    font-size: 14.08px;
    padding: 24px 0 8px;
    text-align: center;
}

/* ── Audio player ── */
.gradio-container audio { width: 100% !important; }
.gradio-container .waveform-container,
.gradio-container .audio-container {
    --waveform-color: #00c2de !important;
    --waveform-progress-color: #00a6bd !important;
    background: var(--brand-input) !important;
    border-color: var(--brand-border) !important;
    border-radius: 8px !important;
    pointer-events: auto !important;
}
.gradio-container .waveform-container * { pointer-events: auto !important; }
.gradio-container .waveform-container svg rect { fill: #00c2de !important; }
.gradio-container .waveform-container button:hover,
.gradio-container .audio-container button:hover { background: #00c2de !important; color: #000 !important; }
.gradio-container .waveform-container button:focus,
.gradio-container .audio-container button:focus { outline-color: #00c2de !important; }

/* ── Transcript file box ── */
.transcript-output .file-preview,
.transcript-output .upload-btn { min-height: unset !important; max-height: 72px !important; }

/* ── Dropdown inner padding — input.border-none is the actual visible text input inside Gradio 6's
   svelte-select; .secondary-wrap is absolutely positioned so .wrap-inner padding doesn't reach it ── */
.gradio-container input.border-none,
.gradio-container .secondary-wrap input { padding: 7px 12px !important; }

/* ── Logs ── */
.logs-box textarea { font-size: 12px !important; }

/* ── Token / output info ── */
.token-info .prose p {
    font-size: var(--desc-size) !important;
    color: var(--brand-muted) !important;
}

/* ── Tab nav spacer (aligns right-column output with left-column tab content) ── */
.tab-nav-spacer { flex-shrink: 0; height: 15px; }

/* ── Separator ── */
.section-sep {
    border: none !important;
    border-top: 1px solid var(--brand-border) !important;
    margin: 12px 0 !important;
}

/* ── Example tab ── */
.load-example-btn { margin-bottom: 8px !important; }

/* ── Voice accordion: top-align columns so dropdowns sit at same y position ── */
#voice-settings-accordion .row,
#voice-settings-accordion [class*="row"] {
    align-items: flex-start !important;
}

/* ── Footer: keep "Built with Gradio", hide everything else ── */
footer button { display: none !important; }
footer .api-info { display: none !important; }
"""


# ── Helpers ───────────────────────────────────────────────────────────────────


def _spinner_html() -> str:
    return (
        '<div class="output-spinner">'
        '<span class="output-spinner-wheel"></span>'
        "<span>Generating podcast… this may take a few minutes.</span>"
        "</div>"
    )


def _placeholder_html() -> str:
    return '<div class="output-placeholder">Your podcast will appear here.</div>'


def _error_html(msg: str) -> str:
    return f'<div class="output-error">{msg}</div>'


def _strip_copyright_header(text: str) -> str:
    """Remove leading HTML comment copyright block from markdown files."""
    return re.sub(r"^\s*<!--.*?-->\s*", "", text, flags=re.DOTALL).lstrip()


# 8 outputs: generate_btn, output_status, audio_output, output_row, transcript_file, token_info, cancel_btn, output_logs
def _idle_btn_updates() -> tuple:
    return gr.update(interactive=True, visible=True), gr.update(visible=False)


def _error_outputs(msg: str) -> tuple:
    idle_gen, idle_cancel = _idle_btn_updates()
    return (
        idle_gen,
        gr.update(value=_error_html(msg)),
        gr.update(visible=False, value=None),
        gr.update(visible=False),
        gr.update(visible=False, value=None),
        gr.update(value=""),
        idle_cancel,
        gr.update(value=""),
    )


def show_loading() -> tuple:
    """Show loading state: disabled generate button, visible cancel button, spinner, cleared log."""
    clear_logs()
    return (
        gr.update(interactive=False, visible=False),
        gr.update(value=_spinner_html()),
        gr.update(visible=False, value=None),
        gr.update(visible=False),
        gr.update(visible=False, value=None),
        gr.update(value=""),
        gr.update(visible=True),
        gr.update(value=""),
    )


def _idle_outputs() -> tuple:
    idle_gen, idle_cancel = _idle_btn_updates()
    return (
        idle_gen,
        gr.update(value=_placeholder_html()),
        gr.update(visible=False, value=None),
        gr.update(visible=False),
        gr.update(visible=False, value=None),
        gr.update(value=""),
        idle_cancel,
        gr.update(value=""),
    )


def cancel_generation(request: gr.Request) -> tuple:
    """Signal the running generation to cancel its backend job and reset UI to idle state."""
    cancel_event = _active_generations.get(request.session_hash)
    if cancel_event is not None:
        cancel_event.set()
    return _idle_outputs()


def load_example() -> tuple:
    """Fill both text areas with bundled example content (copyright header stripped)."""
    target_text = _strip_copyright_header((_EXAMPLES_DIR / "example_target.md").read_text(encoding="utf-8"))
    context_text = _strip_copyright_header((_EXAMPLES_DIR / "example_context.md").read_text(encoding="utf-8"))
    return gr.update(value=target_text), gr.update(value=context_text)


def toggle_voice_2(settings_vals: list[str]) -> gr.update:
    """Disable speaker-2 voice dropdown when Monologue Only is selected."""
    return gr.update(interactive="Monologue Only" not in settings_vals)


def generate_podcast(
    target_file: str | None,
    context_files: list[str] | None,
    settings_vals: list[str],
    voice_1_val: str,
    voice_2_val: str,
    target_text_val: str,
    context_text_val: str,
    input_mode: str,
    request: gr.Request,
) -> tuple:
    """Run podcast generation and return UI updates for all output components."""
    copied_files: list[str] = []

    text_mode = input_mode == INPUT_MODE_TEXT

    # ── Validation ────────────────────────────────────────────────────────────
    if text_mode:
        if not (target_text_val and target_text_val.strip()):
            return _error_outputs("No target text found. Enter target text or click Load example.")
    elif target_file is None or (isinstance(target_file, list) and len(target_file) == 0):
        return _error_outputs("No target document found. Upload a Target PDF or switch to the Use example tab.")

    session = request.session_hash
    cancel_event = threading.Event()
    _active_generations[session] = cancel_event

    try:
        base_url = os.environ["API_SERVICE_URL"]
        podcast_service = PodcastService(base_url=base_url)

        if text_mode:
            audio_path, transcript_path, token_count = podcast_service.generate_podcast(
                target_files=[],
                context_files=[],
                settings=settings_vals,
                voice_1=voice_1_val,
                voice_2=voice_2_val,
                target_markdown=target_text_val.strip(),
                context_markdown=context_text_val.strip() if context_text_val and context_text_val.strip() else None,
                cancel_event=cancel_event,
            )
        else:
            target_list: list[str] = ensure_list(target_file)
            context_list: list[str] = ensure_list(context_files)

            copied_targets = copy_files_to_upload_dir(target_list)
            copied_contexts = copy_files_to_upload_dir(context_list)
            copied_files = copied_targets + copied_contexts

            if not copied_targets:
                cleanup_files(copied_files)
                return _error_outputs("Failed to process the target file. Please try again.")

            audio_path, transcript_path, token_count = podcast_service.generate_podcast(
                target_files=copied_targets,
                context_files=copied_contexts,
                settings=settings_vals,
                voice_1=voice_1_val,
                voice_2=voice_2_val,
                cancel_event=cancel_event,
            )

            cleanup_files(copied_files)

        no_tts = "No TTS" in settings_vals
        audio_update = (
            gr.update(visible=False, value=None)
            if (no_tts or audio_path is None)
            else gr.update(value=audio_path, visible=True)
        )

        token_value = token_count if token_count is not None else "—"

        # ── Build output info line ────────────────────────────────────────────
        monologue = "Monologue Only" in settings_vals
        if no_tts:
            mode_str = "Monologue · transcript only" if monologue else "Dialogue · transcript only"
        elif "Full audio" in settings_vals:
            mode_str = "Monologue · full audio" if monologue else "Dialogue · full audio"
        else:
            mode_str = "Monologue · preview" if monologue else "Dialogue · preview"

        voice_str = voice_1_val if monologue else f"{voice_1_val} / {voice_2_val}"
        info_md = f"Tokens: {token_value} · Voice: {voice_str} · {mode_str}"

        idle_gen, idle_cancel = _idle_btn_updates()
        return (
            idle_gen,
            gr.update(value=""),
            audio_update,
            gr.update(visible=True),
            gr.update(value=transcript_path, visible=True),
            gr.update(value=info_md),
            idle_cancel,
            gr.update(),
        )

    except GenerationCancelled:
        log.info("Generation cancelled.")
        cleanup_files(copied_files)
        return _idle_outputs()

    except Exception as exc:
        log.error("Generation failed: %s", exc)
        cleanup_files(copied_files)
        return _error_outputs("Generation failed — see the status log for details.")

    finally:
        if _active_generations.get(session) is cancel_event:
            del _active_generations[session]


# ── Gradio UI ─────────────────────────────────────────────────────────────────

with gr.Blocks(
    analytics_enabled=False,
    title="PDF to Podcast",
) as demo:

    # ── Header ────────────────────────────────────────────────────────────────
    gr.HTML(
        f"""
    <header class="brand-header">
      <div class="brand-heading">
        <div class="brand-logo">
          <img src="{logo}" alt="AMD logo">
          <div class="brand-subtitle">SOLUTION BLUEPRINTS</div>
        </div>
        <span class="brand-divider" aria-hidden="true"></span>
        <div class="brand-title">
          <h1>PDF to Podcast</h1>
          <div class="brand-description">
            Upload a PDF, generate a podcast-style discussion, and listen to the result.
          </div>
        </div>
      </div>
    </header>
    """
    )

    # ── Main workspace ────────────────────────────────────────────────────────
    with gr.Row(equal_height=False):

        # ── LEFT COLUMN — inputs ──────────────────────────────────────────────
        with gr.Column(scale=1, elem_classes=["panel"]):

            input_mode = gr.State(INPUT_MODE_PDF)

            with gr.Tabs():

                # Tab 1: Upload PDF
                with gr.Tab("Upload PDF") as upload_tab:
                    with gr.Group(elem_id="upload-pdf-group"):
                        with gr.Row(elem_id="upload-pdf-headers"):
                            gr.HTML(
                                '<div class="file-col-title">Target document</div>'
                                '<div class="file-col-info">The source document — text is extracted from this file to build the podcast script.</div>'
                            )
                            gr.HTML(
                                '<div class="file-col-title">Context document (optional)</div>'
                                '<div class="file-col-info">Optional extra PDFs the LLM may consult for background information. Not the main podcast source.</div>'
                            )
                        with gr.Row(elem_id="upload-pdf-files"):
                            target_file = gr.File(
                                label="",
                                file_types=[".pdf"],
                                show_label=False,
                            )
                            context_files = gr.File(
                                label="",
                                file_types=[".pdf"],
                                file_count="multiple",
                                show_label=False,
                            )

                # Tab 2: Use example
                with gr.Tab("Use example") as example_tab:
                    example_btn = gr.Button(
                        "Load example",
                        size="sm",
                        elem_classes=["load-example-btn"],
                    )
                    with gr.Row():
                        target_text = gr.Textbox(
                            label="Target document",
                            placeholder="Paste or type the document text that will be turned into a podcast script…",
                            lines=10,
                            elem_classes=["document-textbox"],
                            info=(
                                "The source text for the podcast. "
                                "Click 'Load example' above to pre-fill with a demo document."
                            ),
                        )
                        context_text = gr.Textbox(
                            label="Context document (optional)",
                            placeholder="Paste optional background or reference text…",
                            lines=10,
                            elem_classes=["document-textbox"],
                            info=("Optional extra context the LLM may reference. " "Not the main podcast source."),
                        )

            # Voice settings
            with gr.Accordion("Voice settings", open=False, elem_id="voice-settings-accordion"):
                with gr.Row():
                    voice_1 = gr.Dropdown(
                        choices=VOICE_OPTIONS,
                        value=DEFAULT_VOICE_SPEAKER_1,
                        label="Speaker 1 voice",
                        allow_custom_value=True,
                        elem_classes=["voice-field"],
                    )
                    voice_2 = gr.Dropdown(
                        choices=VOICE_OPTIONS,
                        value=DEFAULT_VOICE_SPEAKER_2,
                        label="Speaker 2 voice — disabled in monologue mode",
                        allow_custom_value=True,
                        elem_classes=["voice-field"],
                    )

            # Additional settings
            settings = gr.CheckboxGroup(
                choices=["Monologue Only", "No TTS", "Full audio"],
                label="Additional settings",
                info=(
                    "Monologue Only: single speaker, no dialogue. "
                    "No TTS: skip audio, transcript only. "
                    "Full audio: generate complete audio (otherwise limited to a preview). "
                    "If none are selected, a two-speaker dialogue with a short audio preview is generated."
                ),
            )

            generate_btn = gr.Button("Generate Podcast", variant="primary", size="lg")
            cancel_btn = gr.Button("Cancel", variant="secondary", size="lg", visible=False)

        # ── RIGHT COLUMN — outputs ────────────────────────────────────────────
        with gr.Column(scale=1, elem_classes=["panel"]):

            # Spacer: aligns output content with the tab content start in the left column
            gr.HTML('<div class="tab-nav-spacer"></div>')

            # Status / spinner / placeholder
            output_status = gr.HTML(value=_placeholder_html())

            # Audio player (hidden until ready)
            audio_output = gr.Audio(
                type="filepath",
                label="Generated podcast audio",
                visible=False,
            )

            # Transcript + output info row (hidden until ready)
            with gr.Row(visible=False) as output_row:
                transcript_file = gr.File(
                    visible=False,
                    interactive=False,
                    label="Podcast transcript",
                    elem_classes=["transcript-output"],
                )
                token_info = gr.Markdown(
                    value="",
                    elem_classes=["token-info"],
                )

            # Separator
            gr.HTML('<hr class="section-sep">')

            # Status log
            output_logs = gr.Textbox(
                label="Status",
                placeholder="Generation progress will appear here…",
                lines=12,
                max_lines=16,
                interactive=False,
                elem_classes=["logs-box"],
            )

    # Inject CSS and dark-mode JS
    gr.HTML(f"<style>{CUSTOM_CSS}</style>")
    demo.load(fn=None, js=FORCE_DARK_JS)

    # ── Log timer ─────────────────────────────────────────────────────────────
    timer = gr.Timer()
    timer.tick(read_logs, None, output_logs)

    # ── Event: tab switch → input source ──────────────────────────────────────
    upload_tab.select(lambda: INPUT_MODE_PDF, outputs=input_mode, queue=False, show_progress="hidden")
    example_tab.select(lambda: INPUT_MODE_TEXT, outputs=input_mode, queue=False, show_progress="hidden")

    # ── Event: load example ───────────────────────────────────────────────────
    example_btn.click(
        load_example,
        outputs=[target_text, context_text],
        queue=False,
    )

    # ── Event: monologue toggle → disable voice 2 ─────────────────────────────
    settings.change(
        toggle_voice_2,
        inputs=settings,
        outputs=voice_2,
        queue=False,
        show_progress="hidden",
    )

    # ── Event: generate podcast (chained) ────────────────────────────────────
    _gen_outputs = [
        generate_btn,
        output_status,
        audio_output,
        output_row,
        transcript_file,
        token_info,
        cancel_btn,
        output_logs,
    ]

    generation_event = generate_btn.click(
        show_loading,
        outputs=_gen_outputs,
        queue=False,
        show_progress="hidden",
    ).then(
        generate_podcast,
        inputs=[target_file, context_files, settings, voice_1, voice_2, target_text, context_text, input_mode],
        outputs=_gen_outputs,
        show_progress="hidden",
    )

    # ── Event: cancel generation ──────────────────────────────────────────────
    cancel_btn.click(
        cancel_generation,
        outputs=_gen_outputs,
        cancels=[generation_event],
        queue=False,
        show_progress="hidden",
    )


if __name__ == "__main__":
    demo.launch(
        server_name="0.0.0.0",
        root_path=os.environ.get("PROXY_PREFIX"),
        allowed_paths=[
            UPLOAD_DIR.absolute().as_posix(),
            OUTPUT_DIR.absolute().as_posix(),
        ],
    )
