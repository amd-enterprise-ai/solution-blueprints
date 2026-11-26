# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""HTTP API and static frontend host for the preventative healthcare blueprint."""

from __future__ import annotations

import asyncio
import io
import json
import os
import uuid
import zipfile
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openai import APIConnectionError, APIStatusError, OpenAI
from preventative_healthcare import (
    DOCTOR_CRITIC_PROMPT,
    EPIDEMIOLOGIST_PROMPT,
    OUTREACH_EMAIL_PROMPT_TEMPLATE,
    USER_PROXY_PROMPT,
    discover_model,
    explain_patient_matches,
    find_patients,
    target_patients_outreach,
    write_outreach_emails,
)
from pydantic import BaseModel, Field, ValidationError

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
RUNS_DIR = Path(os.environ.get("PREVENTATIVE_RUNS_DIR", "/tmp/preventative-healthcare-runs"))
RUNS_DIR.mkdir(parents=True, exist_ok=True)

REQUIRED_COLUMNS = [
    "patient_id",
    "First Name",
    "Last Name",
    "Email",
    "Patient diagnosis summary",
    "age",
    "gender",
    "condition",
]

DEFAULT_PROMPTS = {
    "user_proxy_prompt": USER_PROXY_PROMPT,
    "epidemiologist_prompt": EPIDEMIOLOGIST_PROMPT,
    "doctor_critic_prompt": DOCTOR_CRITIC_PROMPT,
    "outreach_email_prompt": OUTREACH_EMAIL_PROMPT_TEMPLATE,
}
prompt_state = dict(DEFAULT_PROMPTS)
runs: dict[str, dict[str, Any]] = {}
ErrorCategory = Literal["prompt", "data", "system"]

app = FastAPI(title="Preventative Healthcare API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AssistantRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    patient_id: str | None = None


class EmailUpdate(BaseModel):
    content: str = Field(min_length=1)


class RegenerateRequest(BaseModel):
    provider_name: str | None = None
    provider_email: str | None = None
    provider_phone: str | None = None
    outreach_email_prompt: str | None = None


class ScreeningCriteria(BaseModel):
    """The filter contract supported by the patient CSV."""

    min_age: int = Field(ge=0, le=120)
    max_age: int = Field(ge=0, le=120)
    gender: Literal["None", "M", "F"]
    criteria: str = Field(min_length=1, max_length=200)


def format_criteria_validation_error(error: ValidationError) -> str:
    """Turn structured criteria validation failures into an actionable message."""
    labels = {
        "min_age": "Minimum age",
        "max_age": "Maximum age",
        "gender": "Gender",
        "criteria": "Condition",
    }
    messages: list[str] = []
    for issue in error.errors():
        field = str(issue["loc"][0]) if issue.get("loc") else "criteria"
        label = labels.get(field, field.replace("_", " ").capitalize())
        error_type = issue.get("type")
        if error_type == "less_than_equal":
            messages.append(f"{label} must be 120 or below")
        elif error_type == "greater_than_equal":
            messages.append(f"{label} must be 0 or above")
        elif error_type == "string_too_short":
            messages.append(f"{label} cannot be empty")
        elif error_type == "string_too_long":
            messages.append(f"{label} is too long (maximum 200 characters)")
        elif error_type == "literal_error":
            messages.append(f"{label} must be M, F, or None")
        else:
            messages.append(f"{label} has an invalid value")
    return (
        "The agents returned screening criteria that cannot be used. "
        + "; ".join(messages)
        + ". Please revise the prompt so it produces a minimum age, maximum age, "
        "gender (M, F, or None), and a non-empty condition."
    )


def llm_config() -> tuple[list[dict[str, Any]], str, str]:
    base_url = (os.environ.get("OPENAI_BASE_URL") or "").strip().rstrip("/")
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not base_url:
        raise HTTPException(status_code=503, detail="OPENAI_BASE_URL is not configured")
    try:
        model = (os.environ.get("OPENAI_MODEL") or "").strip() or discover_model(base_url, api_key)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Could not discover LLM model: {exc}") from exc
    return [{"model": model, "base_url": base_url, "api_key": api_key, "price": [0.0, 0.0]}], base_url, api_key


def validate_frame(frame: pd.DataFrame) -> None:
    missing = [column for column in REQUIRED_COLUMNS if column not in frame.columns]
    if missing:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "CSV is missing required columns",
                "category": "data",
                "missing_columns": missing,
                "required_columns": REQUIRED_COLUMNS,
            },
        )


def frame_records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return json.loads(frame.where(pd.notna(frame), None).to_json(orient="records"))


def run_summary(run: dict[str, Any]) -> dict[str, Any]:
    matches = run["matches"]
    reasons = matches["match_reason"].value_counts().to_dict() if not matches.empty else {}
    return {
        "total_records": int(len(run["patients"])),
        "matched_patients": int(len(matches)),
        "match_reasons": {str(key): int(value) for key, value in reasons.items()},
        "drafts_generated": len(run["emails"]),
        "generation_failures": run.get("generation_failures", []),
    }


async def execute_campaign(
    campaign_id: str,
    frame: pd.DataFrame,
    screening_task: str,
    provider_name: str,
    provider_email: str,
    provider_phone: str,
    prompts: dict[str, str],
) -> None:
    run = runs[campaign_id]
    run_dir: Path = run["run_dir"]
    run_dir.mkdir(parents=True, exist_ok=True)
    config, base_url, api_key = llm_config()
    log: list[str] = run["log"]
    log.extend(["Campaign accepted", f"Loaded {len(frame)} patient records"])

    try:
        log.append("Generating screening criteria with Epidemiologist and Doctor Critic agents")
        criteria_text = await target_patients_outreach(
            screening_task,
            config,
            log_fn=log.append,
            user_proxy_prompt=prompts["user_proxy_prompt"],
            epidemiologist_prompt=prompts["epidemiologist_prompt"],
            doctor_critic_prompt=prompts["doctor_critic_prompt"],
        )
        log.append("Extracting structured filter parameters")
        criteria_frame_path = run_dir / "patients.csv"
        frame.to_csv(criteria_frame_path, index=False)
        _, extracted_arguments = await find_patients(
            criteria_text, config, log_fn=log.append, patients_file_path=str(criteria_frame_path)
        )
        try:
            arguments = ScreeningCriteria.model_validate(extracted_arguments).model_dump()
        except ValidationError as exc:
            raise ValueError(format_criteria_validation_error(exc)) from exc
        explainable_matches = explain_patient_matches(frame, arguments)
        log.append(f"Selected {len(explainable_matches)} patients using the existing age/condition/gender rules")

        emails_dir = run_dir / "emails"
        await write_outreach_emails(
            explainable_matches,
            screening_task,
            arguments,
            OpenAI(api_key=api_key or "dummy", base_url=base_url),
            config[0]["model"],
            phone=provider_phone,
            email=provider_email,
            name=provider_name,
            log_fn=log.append,
            outreach_email_prompt_template=prompts["outreach_email_prompt"],
            output_dir=str(emails_dir),
        )
        emails: dict[str, str] = {}
        for path in emails_dir.glob("*_email.txt"):
            emails[path.name] = path.read_text()
        run.update(
            {
                "status": "completed",
                "screening_task": screening_task,
                "provider_name": provider_name,
                "provider_email": provider_email,
                "provider_phone": provider_phone,
                "prompts": prompts,
                "patients": frame,
                "matches": explainable_matches,
                "criteria_text": criteria_text,
                "criteria": arguments,
                "emails": emails,
                "email_paths": {path.name: path.resolve() for path in emails_dir.glob("*_email.txt")},
                "log": log,
                "base_url": base_url,
                "api_key": api_key,
                "model": config[0]["model"],
            }
        )
    except (APIConnectionError, APIStatusError, HTTPException) as exc:
        run = runs[campaign_id]
        run.update({"status": "failed", "error": str(exc), "error_category": "system", "log": log})
    except ValueError as exc:
        runs[campaign_id].update({"status": "failed", "error": str(exc), "error_category": "prompt", "log": log})
    except Exception as exc:  # pragma: no cover - protects background request state
        runs[campaign_id].update({"status": "failed", "error": str(exc), "error_category": "system", "log": log})


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/prompts")
async def get_prompts() -> dict[str, str]:
    return prompt_state


@app.put("/api/prompts")
async def update_prompts(prompts: dict[str, str]) -> dict[str, str]:
    unknown = set(prompts) - set(DEFAULT_PROMPTS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown prompt keys: {sorted(unknown)}")
    prompt_state.update({key: value for key, value in prompts.items() if value.strip()})
    return prompt_state


@app.post("/api/prompts/reset")
async def reset_prompts() -> dict[str, str]:
    prompt_state.clear()
    prompt_state.update(DEFAULT_PROMPTS)
    return prompt_state


@app.post("/api/campaigns")
async def create_campaign(
    screening_task: str = Form(...),
    provider_name: str = Form(...),
    provider_email: str = Form(...),
    provider_phone: str = Form(...),
    csv_file: UploadFile | None = File(None),
    use_default_dataset: bool = Form(False),
    prompts: str | None = Form(None),
) -> dict[str, str]:
    if not screening_task.strip():
        raise HTTPException(status_code=400, detail="Screening task is required")
    if csv_file:
        content = await csv_file.read()
        try:
            frame = pd.read_csv(io.BytesIO(content))
        except Exception as exc:
            raise HTTPException(
                status_code=400, detail={"category": "data", "message": f"Could not read CSV: {exc}"}
            ) from exc
    elif use_default_dataset:
        frame = pd.read_csv(DATA_DIR / "patients.csv")
    else:
        raise HTTPException(
            status_code=400,
            detail={"category": "data", "message": "Upload a CSV or select the default dataset"},
        )
    validate_frame(frame)

    campaign_id = uuid.uuid4().hex
    selected_prompts = dict(prompt_state)
    if prompts:
        try:
            selected_prompts.update(json.loads(prompts))
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="prompts must be valid JSON") from exc
    run_dir = (RUNS_DIR.resolve() / campaign_id).resolve()
    run_dir.relative_to(RUNS_DIR.resolve())
    runs[campaign_id] = {
        "status": "processing",
        "patients": frame,
        "emails": {},
        "email_paths": {},
        "run_dir": run_dir,
        "log": [],
    }
    asyncio.create_task(
        execute_campaign(
            campaign_id,
            frame,
            screening_task,
            provider_name,
            provider_email,
            provider_phone,
            selected_prompts,
        )
    )
    return {"campaign_id": campaign_id}


@app.get("/api/campaigns/{campaign_id}")
async def get_campaign(campaign_id: str) -> dict[str, Any]:
    run = runs.get(campaign_id)
    if not run:
        raise HTTPException(status_code=404, detail="Campaign not found")
    response: dict[str, Any] = {"campaign_id": campaign_id, "status": run["status"], "log": run.get("log", [])}
    if run["status"] == "completed":
        response.update(
            {
                "criteria_text": run["criteria_text"],
                "criteria": run["criteria"],
                "summary": run_summary(run),
                "patients": frame_records(run["matches"]),
                "emails": [{"filename": name, "content": content} for name, content in run["emails"].items()],
            }
        )
    if run.get("error"):
        response["error"] = run["error"]
        response["error_category"] = run.get("error_category", "system")
    return response


@app.put("/api/campaigns/{campaign_id}/emails/{filename}")
async def update_email(campaign_id: str, filename: str, update: EmailUpdate) -> dict[str, str]:
    run = runs.get(campaign_id)
    if not run or filename not in run.get("emails", {}):
        raise HTTPException(status_code=404, detail="Draft not found")
    path = run.get("email_paths", {}).get(filename)
    if not isinstance(path, Path):
        raise HTTPException(status_code=404, detail="Draft file not found")
    run["emails"][filename] = update.content
    path.write_text(update.content)
    return {"status": "saved"}


@app.post("/api/campaigns/{campaign_id}/emails/{filename}/regenerate")
async def regenerate_email(
    campaign_id: str,
    filename: str,
    request: RegenerateRequest = Body(default_factory=RegenerateRequest),
) -> dict[str, str]:
    run = runs.get(campaign_id)
    if not run or filename not in run.get("emails", {}):
        raise HTTPException(status_code=404, detail="Draft not found")
    email_path = run.get("email_paths", {}).get(filename)
    if not isinstance(email_path, Path):
        raise HTTPException(status_code=404, detail="Draft file not found")
    patient_name = filename.removesuffix("_email.txt")
    selected = run["matches"].loc[
        run["matches"].apply(lambda row: f"{row['First Name']}_{row['Last Name']}" == patient_name, axis=1)
    ]
    if selected.empty:
        raise HTTPException(status_code=404, detail="Patient for draft not found")
    if request.provider_name is not None:
        run["provider_name"] = request.provider_name
    if request.provider_email is not None:
        run["provider_email"] = request.provider_email
    if request.provider_phone is not None:
        run["provider_phone"] = request.provider_phone
    if request.outreach_email_prompt is not None and request.outreach_email_prompt.strip():
        run["prompts"]["outreach_email_prompt"] = request.outreach_email_prompt
    await write_outreach_emails(
        selected,
        run["screening_task"],
        run["criteria"],
        OpenAI(api_key=run["api_key"] or "dummy", base_url=run["base_url"]),
        run["model"],
        phone=run["provider_phone"],
        email=run["provider_email"],
        name=run["provider_name"],
        outreach_email_prompt_template=run["prompts"]["outreach_email_prompt"],
        output_dir=str(email_path.parent),
    )
    content = email_path.read_text()
    run["emails"][filename] = content
    return {"filename": filename, "content": content}


@app.post("/api/campaigns/{campaign_id}/assistant")
async def campaign_assistant(campaign_id: str, request: AssistantRequest) -> dict[str, str]:
    run = runs.get(campaign_id)
    if not run or run.get("status") != "completed":
        raise HTTPException(status_code=404, detail="Completed campaign not found")
    patient = None
    if request.patient_id:
        patient_rows = run["matches"][run["matches"]["patient_id"].astype(str) == request.patient_id]
        if not patient_rows.empty:
            patient = patient_rows.iloc[0].to_dict()
    context = {
        "screening_task": run["screening_task"],
        "criteria_text": run["criteria_text"],
        "filter_parameters": run["criteria"],
        "campaign_summary": run_summary(run),
        "selected_patient": patient,
        "matched_patients": frame_records(run["matches"]),
    }
    config, base_url, api_key = llm_config()
    client = OpenAI(api_key=api_key or "dummy", base_url=base_url)
    prompt = (
        "You are a read-only campaign explanation assistant. Explain the supplied campaign context "
        "without changing eligibility, making diagnoses, or inventing medical facts. If asked to change "
        "criteria, explain that the campaign must be regenerated. Search matched_patients by name before "
        "saying that someone was not selected, and answer the user's question directly.\n\n"
        f"Campaign context:\n{json.dumps(context, default=str, indent=2)}\n\nQuestion: {request.question}"
    )
    response = await asyncio.to_thread(
        client.chat.completions.create,
        model=config[0]["model"],
        messages=[
            {
                "role": "system",
                "content": (
                    "You explain campaign results; you do not make clinical decisions. "
                    "Respond in concise Markdown (headings, bullets, and bold where helpful)."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        max_tokens=2048,
        temperature=0,
    )
    return {"answer": response.choices[0].message.content if response.choices else ""}


@app.get("/api/campaigns/{campaign_id}/download")
async def download_campaign(campaign_id: str, selected: list[str] | None = Query(None)) -> StreamingResponse:
    run = runs.get(campaign_id)
    if not run or run.get("status") != "completed":
        raise HTTPException(status_code=404, detail="Completed campaign not found")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        filenames = selected or list(run["emails"])
        for filename in filenames:
            if filename not in run["emails"]:
                raise HTTPException(status_code=404, detail=f"Draft not found: {filename}")
            content = run["emails"][filename]
            bundle.writestr(filename, content)
    archive.seek(0)
    return StreamingResponse(
        archive,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{campaign_id}-patient-emails.zip"'},
    )


STATIC_DIR = ROOT / "static"
if STATIC_DIR.exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.get("/{path:path}")
async def frontend(path: str) -> FileResponse:
    index = STATIC_DIR / "index.html"
    if not index.exists():
        raise HTTPException(status_code=404, detail="Frontend has not been built")
    return FileResponse(index)
