// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useMemo, useRef, useState } from "react";
import Markdown from "react-markdown";
import brandLogo from "./assets/AMD_E_Wh_RGB.png";

type PromptKey = "user_proxy_prompt" | "epidemiologist_prompt" | "doctor_critic_prompt" | "outreach_email_prompt";
type PromptState = Record<PromptKey, string>;
type Patient = Record<string, string | number | null>;
type EmailDraft = { filename: string; content: string };
type ErrorCategory = "prompt" | "data" | "system";
type Campaign = {
  campaign_id: string;
  status: "processing" | "completed" | "failed";
  log: string[];
  error?: string;
  error_category?: ErrorCategory;
  criteria_text?: string;
  criteria?: Record<string, string | number>;
  summary?: {
    total_records: number;
    matched_patients: number;
    match_reasons: Record<string, number>;
    drafts_generated: number;
    generation_failures: string[];
  };
  patients?: Patient[];
  emails?: EmailDraft[];
};

const requiredColumns = "patient_id, First Name, Last Name, Email, Patient diagnosis summary, age, gender, condition";
const fallbackPrompts: PromptState = {
  user_proxy_prompt: "The backend default prompt will be loaded when the API is available.",
  epidemiologist_prompt: "The backend default prompt will be loaded when the API is available.",
  doctor_critic_prompt: "The backend default prompt will be loaded when the API is available.",
  outreach_email_prompt: "The backend default prompt will be loaded when the API is available.",
};
const promptLabels: Record<PromptKey, { title: string; help: string }> = {
  user_proxy_prompt: {
    title: "User Proxy",
    help: "Starts the screening-criteria conversation. Keep it focused on accepting the user's screening request.",
  },
  epidemiologist_prompt: {
    title: "Epidemiologist",
    help: "Must return one set of minimum age, maximum age, gender, and one previous condition, with reasoning and TERMINATE at the end.",
  },
  doctor_critic_prompt: {
    title: "Doctor Critic",
    help: "Reviews the Epidemiologist output and must restate the final criteria immediately before TERMINATE.",
  },
  outreach_email_prompt: {
    title: "Outreach Email",
    help: "Uses the existing placeholders: {patient}, {arguments_criteria}, {first_name}, {last_name}, {user_proposal}, {name}, {phone}, and {email}.",
  },
};
const criteriaLabels: Record<string, string> = {
  min_age: "Minimum age",
  max_age: "Maximum age",
  gender: "Gender",
  criteria: "Condition",
};

class RequestError extends Error {
  category: ErrorCategory;

  constructor(message: string, category: ErrorCategory = "system") {
    super(message);
    this.category = category;
  }
}

async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body != null && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    const detail = payload.detail;
    const message = typeof detail === "string" ? detail : detail?.message || JSON.stringify(detail);
    throw new RequestError(message, detail?.category || "system");
  }
  return response.json() as Promise<T>;
}

const initialScreeningTask = "Colonoscopy screening";
const initialProviderName = "Doctor example name";
const initialProviderEmail = "doctor@doctor.com";
const initialProviderPhone = "123-456-7890";

export default function App() {
  const [screeningTask, setScreeningTask] = useState(initialScreeningTask);
  const [providerName, setProviderName] = useState(initialProviderName);
  const [providerEmail, setProviderEmail] = useState(initialProviderEmail);
  const [providerPhone, setProviderPhone] = useState(initialProviderPhone);
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [useDefault, setUseDefault] = useState(true);
  const [campaign, setCampaign] = useState<Campaign | null>(null);
  const [activePatient, setActivePatient] = useState<Patient | null>(null);
  const [selectedDraft, setSelectedDraft] = useState<string | null>(null);
  const [selectedEmails, setSelectedEmails] = useState<Set<string>>(new Set());
  const [activity, setActivity] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [prompts, setPrompts] = useState<PromptState | null>(null);
  const [showPrompts, setShowPrompts] = useState(false);
  const [assistantQuestion, setAssistantQuestion] = useState("");
  const [assistantAnswer, setAssistantAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [saveMessage, setSaveMessage] = useState("");
  const [promptSaveMessage, setPromptSaveMessage] = useState("");
  const activityEndRef = useRef<HTMLDivElement>(null);
  const csvInputRef = useRef<HTMLInputElement>(null);
  const canGenerate = Boolean(screeningTask.trim() && (useDefault || csvFile));

  const activeDraft = useMemo(
    () => campaign?.emails?.find((draft) => draft.filename === selectedDraft) || null,
    [campaign, selectedDraft],
  );
  const workflowStage = campaign?.status === "completed" ? "review" : campaign?.status === "processing" ? "generate" : "configure";
  const cleanCriteriaText = campaign?.criteria_text?.replace(/\bTERMINATE\b/gi, "").replace(/\s{2,}/g, " ").trim();

  useEffect(() => {
    api<PromptState>("/api/prompts").then(setPrompts).catch(() => setPrompts(fallbackPrompts));
  }, []);

  useEffect(() => {
    activityEndRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [activity]);

  const clearCsvFile = () => {
    setCsvFile(null);
    if (csvInputRef.current) csvInputRef.current.value = "";
  };

  const resetPrompts = async () => {
    try {
      setPrompts(await api<PromptState>("/api/prompts/reset", { method: "POST" }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not reset prompts");
    }
  };

  const resetSession = () => {
    setScreeningTask(initialScreeningTask);
    setProviderName(initialProviderName);
    setProviderEmail(initialProviderEmail);
    setProviderPhone(initialProviderPhone);
    setUseDefault(true);
    clearCsvFile();
    setCampaign(null);
    setActivePatient(null);
    setSelectedDraft(null);
    setSelectedEmails(new Set());
    setActivity([]);
    setError("");
    setAssistantQuestion("");
    setAssistantAnswer("");
    setSaveMessage("");
    void resetPrompts();
  };

  const runCampaign = async () => {
    if (!useDefault && !csvFile) {
      setError("Upload a CSV file, or enable the default dataset.");
      return;
    }
    setBusy(true);
    setError("");
    setActivity(["Submitting campaign…"]);
    setActivePatient(null);
    setSelectedDraft(null);
    setSelectedEmails(new Set());
    setAssistantQuestion("");
    setAssistantAnswer("");
    setSaveMessage("");
    setCampaign({ campaign_id: "", status: "processing", log: ["Submitting campaign…"] });
    const form = new FormData();
    form.append("screening_task", screeningTask);
    form.append("provider_name", providerName);
    form.append("provider_email", providerEmail);
    form.append("provider_phone", providerPhone);
    form.append("use_default_dataset", String(useDefault));
    if (!useDefault && csvFile) form.append("csv_file", csvFile);
    if (prompts) form.append("prompts", JSON.stringify(prompts));
    try {
      const created = await api<{ campaign_id: string }>("/api/campaigns", { method: "POST", headers: {}, body: form });
      let current: Campaign;
      do {
        await new Promise((resolve) => setTimeout(resolve, 800));
        current = await api<Campaign>(`/api/campaigns/${created.campaign_id}`);
        setCampaign(current);
        setActivity(current.log || []);
      } while (current.status === "processing");
      if (current.status === "failed") setError(current.error || "Campaign failed");
      if (current.status === "completed" && current.emails?.length) {
        const firstDraft = current.emails[0];
        setSelectedDraft(firstDraft.filename);
        setActivePatient(current.patients?.find((patient) =>
          `${patient["First Name"]}_${patient["Last Name"]}_email.txt` === firstDraft.filename,
        ) || null);
      }
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "Campaign failed";
      setError(message);
      setActivity([]);
      setCampaign({
        campaign_id: "",
        status: "failed",
        log: [],
        error: message,
        error_category: reason instanceof RequestError ? reason.category : "system",
      });
    } finally {
      setBusy(false);
    }
  };

  const savePrompt = async () => {
    if (!prompts) return;
    try {
      setPrompts(await api<PromptState>("/api/prompts", { method: "PUT", body: JSON.stringify(prompts) }));
      setPromptSaveMessage("Prompt changes saved for this session.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save prompts");
    }
  };

  const askAssistant = async () => {
    if (!campaign?.campaign_id || !assistantQuestion.trim()) return;
    setBusy(true);
    setAsking(true);
    setAssistantAnswer("");
    try {
      const result = await api<{ answer: string }>(`/api/campaigns/${campaign.campaign_id}/assistant`, {
        method: "POST",
        body: JSON.stringify({ question: assistantQuestion, patient_id: activePatient?.patient_id == null ? null : String(activePatient.patient_id) }),
      });
      setAssistantAnswer(result.answer);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Assistant request failed");
    } finally {
      setAsking(false);
      setBusy(false);
    }
  };

  const saveDraft = async () => {
    if (!campaign?.campaign_id || !activeDraft) return;
    try {
      await api(`/api/campaigns/${campaign.campaign_id}/emails/${encodeURIComponent(activeDraft.filename)}`, {
        method: "PUT",
        body: JSON.stringify({ content: activeDraft.content }),
      });
      setSaveMessage("Draft saved.");
      const download = URL.createObjectURL(new Blob([activeDraft.content], { type: "text/plain;charset=utf-8" }));
      const link = document.createElement("a");
      link.href = download;
      link.download = activeDraft.filename;
      link.click();
      URL.revokeObjectURL(download);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save draft");
    }
  };

  const regenerateDraft = async () => {
    if (!campaign?.campaign_id || !selectedDraft) return;
    setBusy(true);
    setRegenerating(true);
    setSaveMessage("");
    try {
      const updated = await api<EmailDraft>(
        `/api/campaigns/${campaign.campaign_id}/emails/${encodeURIComponent(selectedDraft)}/regenerate`,
        {
          method: "POST",
          body: JSON.stringify({
            provider_name: providerName,
            provider_email: providerEmail,
            provider_phone: providerPhone,
            outreach_email_prompt: prompts?.outreach_email_prompt,
          }),
        },
      );
      setCampaign((current) => current && current.emails
        ? { ...current, emails: current.emails.map((draft) => draft.filename === updated.filename ? updated : draft) }
        : current);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not regenerate draft");
    } finally {
      setRegenerating(false);
      setBusy(false);
    }
  };

  const updateDraft = (content: string) => {
    if (!selectedDraft) return;
    setCampaign((current) =>
      current && current.emails
        ? { ...current, emails: current.emails.map((draft) => draft.filename === selectedDraft ? { ...draft, content } : draft) }
        : current,
    );
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-lockup">
          <img className="brand-logo" src={brandLogo} alt="AMD" />
          <span>SOLUTION BLUEPRINTS</span>
        </div>
        <div className="brand-copy">
          <h1>Preventative Healthcare</h1>
          <p>Choose the default synthetic dataset or upload a CSV, describe the screening task, and run the agent workflow.</p>
        </div>
      </header>

      <main className="layout">
        <aside className="sidebar">
          <section>
            <div className="eyebrow">Customize Agent Prompts</div>
            <p className="muted">The agents use LLMs and natural language understanding to organize the tasks they need to accomplish. You can modify each agent's instructions before running a campaign.</p>
            <button className="settings-trigger" onClick={() => setShowPrompts(true)}><span>⚙</span> Open settings</button>
          </section>

          <section>
            <div className="eyebrow subsection-label">Patient Data and Screening Task</div>
            <label className="checkbox"><input type="checkbox" checked={useDefault} onChange={(event) => {
              const checked = event.target.checked;
              setUseDefault(checked);
              if (checked) clearCsvFile();
            }} /> Use default dataset (recommended)</label>
            <label className="optional-upload">Optional: upload your own CSV file
              <input ref={csvInputRef} type="file" accept=".csv" onChange={(event) => {
                const file = event.target.files?.[0] || null;
                setCsvFile(file);
                if (file) setUseDefault(false);
              }} />
            </label>
            {csvFile && <div className="upload-file-row"><span className="muted" title={csvFile.name}>Attached: {csvFile.name}</span><button type="button" className="text-button" onClick={() => { clearCsvFile(); setUseDefault(true); }}>Discard upload</button></div>}
            <details>
              <summary>CSV format help</summary>
              <p>Your CSV must contain exactly these required fields:</p>
              <code>{requiredColumns}</code>
              <p>Age must be numeric. Gender should use M or F. Condition is used for case-insensitive keyword matching.</p>
            </details>
            <p className="muted">For more information about medical screening tasks, visit the website below.</p>
            <a className="settings-trigger" href="https://www.uspreventiveservicestaskforce.org/uspstf/recommendation-topics/uspstf-a-and-b-recommendations" target="_blank" rel="noreferrer">U.S. Preventive Services Task Force</a>
            <label className="field-label">Screening task
              <input value={screeningTask} onChange={(event) => setScreeningTask(event.target.value)} placeholder="e.g. Colonoscopy screening" />
            </label>
          </section>

          <section>
            <div className="eyebrow">Healthcare Provider Contact Information</div>
            <p className="muted">This information will appear in the generated drafts.</p>
            <label className="field-label">Provider name<input value={providerName} onChange={(event) => setProviderName(event.target.value)} /></label>
            <label className="field-label">Provider email<input value={providerEmail} onChange={(event) => setProviderEmail(event.target.value)} /></label>
            <label className="field-label">Provider phone<input value={providerPhone} onChange={(event) => setProviderPhone(event.target.value)} /></label>
            <div className="button-row">
              <button className="primary" disabled={busy || !canGenerate} onClick={() => void runCampaign()}>Generate outreach drafts</button>
              <button className="secondary" onClick={resetSession}>Start a new screening session</button>
            </div>
            {!useDefault && !csvFile && <p className="muted">Upload a CSV file to generate drafts without the default dataset.</p>}
          </section>
        </aside>

        <section className="content">
          {error && campaign?.status !== "failed" && <div className="error">{error}</div>}
          <section className={`empty-state-panel campaign-workspace ${workflowStage}`}>
            <div className="eyebrow">Campaign workspace</div>
            <h2>Build a preventative outreach campaign</h2>
            <p>Configure your patient dataset and screening task to identify eligible patients and prepare reviewable outreach drafts.</p>
            <div className="workflow-steps">
              <div className={`workflow-step ${workflowStage === "configure" ? "active" : "complete"}`}><b>1</b><span><strong>Configure</strong><small>Dataset and screening task</small></span></div>
              <div className="workflow-line" />
              <div className={`workflow-step ${workflowStage === "generate" ? "active" : workflowStage === "review" ? "complete" : ""}`}><b>2</b><span><strong>Generate</strong><small>Agent criteria and drafts</small></span></div>
              <div className="workflow-line" />
              <div className={`workflow-step ${workflowStage === "review" ? "active" : ""}`}><b>3</b><span><strong>Review</strong><small>Explain and edit results</small></span></div>
            </div>
          </section>
          <section className="card activity"><div className="section-heading"><h2>Activity log</h2><span className="muted">{busy ? "LIVE" : "IDLE"}</span></div>{activity.length ? activity.map((item, index) => <p key={`${item}-${index}`}>● {item}</p>) : <p className="muted">Agent and campaign steps appear here.</p>}<div ref={activityEndRef} /></section>
          <section className={`results-placeholder ${campaign?.status || "idle"}`}>
            {campaign?.status === "processing" && <><span className="spinner" /> Screening results will be shown here when the workflow finishes…</>}
            {campaign?.status === "completed" && "Screening results are ready for review below."}
            {campaign?.status === "failed" && <div className="results-error"><strong>{campaign.error_category === "prompt" ? "Prompt warning" : campaign.error_category === "data" ? "Patient data warning" : "Screening could not be completed"}</strong><span>{error || campaign.error || "The workflow returned an unexpected error."}</span><small>{campaign.error_category === "prompt" ? "Review the agent prompt structure and screening criteria, then try again." : campaign.error_category === "data" ? "Check the CSV format and required columns, then try again." : "Review the campaign settings and try again."}</small></div>}
            {!campaign && "Screening results will be shown here after you run a campaign."}
          </section>
          {campaign?.status === "completed" && campaign.summary && <section className="summary-grid">
            <Metric label="Total records" value={campaign.summary.total_records} />
            <Metric label="Matched patients" value={campaign.summary.matched_patients} />
            <Metric label="Drafts generated" value={campaign.summary.drafts_generated} />
            <Metric label="Failures" value={campaign.summary.generation_failures.length} />
          </section>}

          {campaign?.status === "completed" ? (
            <>
              <section className="card">
                <div className="section-heading"><div><div className="eyebrow">Structured screening criteria</div><h2>Why patients matched</h2></div></div>
                <p>{cleanCriteriaText}</p>
                <div className="criteria">{Object.entries(campaign.criteria || {}).map(([key, value]) => <span key={key}><b>{criteriaLabels[key] || key}</b>{String(value)}</span>)}</div>
                <div className="reason-list">{Object.entries(campaign.summary?.match_reasons || {}).map(([reason, count]) => <span key={reason}>{count} {count === 1 ? "patient" : "patients"} · {reason}</span>)}</div>
              </section>
              <section className="card assistant">
                <div className="eyebrow">Campaign Assistant</div>
                <h2>Ask about this campaign</h2>
                <p className="muted">Read-only explanations using the current criteria, match reason, selected patient, and draft.</p>
                <div className="composer"><textarea value={assistantQuestion} onChange={(event) => setAssistantQuestion(event.target.value)} placeholder="Why was this patient selected?" disabled={asking} /><button className="primary" disabled={busy || !assistantQuestion.trim()} onClick={() => void askAssistant()}>{asking ? "Asking…" : "Ask"}</button></div>
                {asking && <div className="draft-status-row" aria-live="polite"><span className="inline-status"><span className="spinner" /> Generating answer…</span></div>}
                {!asking && assistantAnswer && <div className="answer markdown-answer"><Markdown>{assistantAnswer}</Markdown></div>}
              </section>
              <section className="card">
                <div className="section-heading"><div><div className="eyebrow">Generated Email Review</div><h2>Review and download drafts</h2></div><div className="draft-actions"><span className="muted">{selectedEmails.size} {selectedEmails.size === 1 ? "draft" : "drafts"} selected</span><button className="secondary compact" onClick={() => setSelectedEmails(new Set(campaign.emails?.map((draft) => draft.filename) || []))}>Select all</button><button className="secondary compact" disabled={selectedEmails.size === 0} onClick={() => setSelectedEmails(new Set())}>Clear all</button><a className={`primary link-button ${selectedEmails.size === 0 ? "disabled-link" : ""}`} href={selectedEmails.size ? `/api/campaigns/${campaign.campaign_id}/download?${Array.from(selectedEmails).map((filename) => `selected=${encodeURIComponent(filename)}`).join("&")}` : undefined}>Download selected ZIP</a></div></div>
                <div className="draft-grid">
                  <div className="draft-list-wrap">
                    <div className="draft-list">{campaign.emails?.map((draft) => <label className="draft-row" key={draft.filename}><input type="checkbox" checked={selectedEmails.has(draft.filename)} onChange={(event) => {
                      const next = new Set(selectedEmails);
                      event.target.checked ? next.add(draft.filename) : next.delete(draft.filename);
                      setSelectedEmails(next);
                    }} /><button className={selectedDraft === draft.filename ? "active" : ""} onClick={() => {
                      setSelectedDraft(draft.filename);
                      setActivePatient(campaign.patients?.find((patient) => `${patient["First Name"]}_${patient["Last Name"]}_email.txt` === draft.filename) || null);
                    }}>{draft.filename.replace("_email.txt", "").replace(/_/g, " ")}</button></label>)}</div>
                  </div>
                  <div className="draft-editor">{activePatient && <div className="patient-details"><h3>{activePatient["First Name"]} {activePatient["Last Name"]}</h3><p><b>Email:</b> {activePatient.Email}</p><p><b>Condition:</b> {activePatient.condition}</p><p><b>Diagnosis summary:</b> {activePatient["Patient diagnosis summary"]}</p><p><b>Match reason:</b> {activePatient.match_reason}</p></div>}{activeDraft && <><textarea value={activeDraft.content} onChange={(event) => { updateDraft(event.target.value); setSaveMessage(""); }} /><div className="draft-status-row">{saveMessage && <span className="save-message">{saveMessage}</span>}{regenerating && <span className="inline-status"><span className="spinner" /> Regenerating draft…</span>}</div><div className="button-row"><button className="primary" disabled={busy} onClick={() => void saveDraft()}>Save draft</button><button className="secondary" disabled={busy} onClick={() => void regenerateDraft()}>{regenerating ? "Regenerating…" : "Regenerate draft"}</button></div></>}</div>
                </div>
              </section>
            </>
          ) : null}
        </section>
      </main>
      {showPrompts && <div className="modal-backdrop" role="presentation" onClick={() => setShowPrompts(false)}>
        <section className="prompt-modal" role="dialog" aria-modal="true" aria-labelledby="prompt-settings-title" onClick={(event) => event.stopPropagation()}>
          <div className="section-heading"><div><div className="eyebrow">Customize Agent Prompts</div><h2 id="prompt-settings-title">Prompt settings</h2></div><button className="text-button" onClick={() => setShowPrompts(false)}>Close</button></div>
          <p className="muted">Saved prompts are used for new campaigns and when you regenerate a draft. Follow each tooltip for required structure, placeholders, and termination markers.</p>
          {prompts && <div className="prompt-list">
            {(Object.keys(promptLabels) as PromptKey[]).map((key) => (
              <label key={key} className="field-label">{promptLabels[key].title}<span className="tooltip">?<span>{promptLabels[key].help}</span></span>
                <textarea value={prompts[key]} onChange={(event) => { setPromptSaveMessage(""); setPrompts({ ...prompts, [key]: event.target.value }); }} />
              </label>
            ))}
            {promptSaveMessage && <p className="save-message">{promptSaveMessage}</p>}
            <div className="button-row"><button className="primary" onClick={() => { void savePrompt(); setShowPrompts(false); }}>Save prompt changes</button><button className="secondary" onClick={() => { setPromptSaveMessage(""); void resetPrompts(); }}>Reset prompts to defaults</button></div>
          </div>}
        </section>
      </div>}
    </div>
  );
}

function Metric({ label, value }: { label: string; value: number }) {
  return <div className="metric"><span>{label}</span><strong>{value}</strong></div>;
}
