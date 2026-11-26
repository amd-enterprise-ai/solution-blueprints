// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from "react";
import "./App.css";
import logo from "./assets/AMD_E_Wh_RGB.png";

type AgentEvent = { agent: string; content: string };
const allowedAudioExtensions = [".aif", ".aiff", ".aifc", ".flac", ".mp3", ".ogg", ".wav"];

function encodeWav(chunks: Float32Array[], sampleRate: number): Blob {
  const length = chunks.reduce((total, chunk) => total + chunk.length, 0);
  const buffer = new ArrayBuffer(44 + length * 2);
  const view = new DataView(buffer);
  const writeString = (offset: number, value: string) => [...value].forEach((character, index) => view.setUint8(offset + index, character.charCodeAt(0)));
  writeString(0, "RIFF");
  view.setUint32(4, 36 + length * 2, true);
  writeString(8, "WAVE");
  writeString(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeString(36, "data");
  view.setUint32(40, length * 2, true);
  let offset = 44;
  chunks.forEach((chunk) => chunk.forEach((sample) => {
    const value = Math.max(-1, Math.min(1, sample));
    view.setInt16(offset, value < 0 ? value * 0x8000 : value * 0x7fff, true);
    offset += 2;
  }));
  return new Blob([buffer], { type: "audio/wav" });
}

async function transcribe(audio: File): Promise<string> {
  const body = new FormData();
  body.append("audio", audio);
  const response = await fetch("/transcribe", { method: "POST", body });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Transcription failed");
  return data.text;
}

async function translate(
  context: Record<string, string>,
  maxIterations: number,
  maxTokens: number,
  onEvent: (event: AgentEvent) => void,
) {
  const response = await fetch("/translate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ context, max_iterations: maxIterations, max_tokens: maxTokens }),
  });
  if (!response.ok || !response.body) throw new Error("Translation service is unavailable");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) {
      if (line.trim()) onEvent(JSON.parse(line));
    }
    if (done) break;
  }
  if (buffer.trim()) onEvent(JSON.parse(buffer));
}

function App() {
  const [sourceLanguage, setSourceLanguage] = useState("");
  const [targetLanguage, setTargetLanguage] = useState("");
  const [sourceText, setSourceText] = useState("");
  const [instruction, setInstruction] = useState("");
  const [audio, setAudio] = useState<File | null>(null);
  const [asrEnabled, setAsrEnabled] = useState<boolean | null>(null);
  const [maxUploadBytes, setMaxUploadBytes] = useState(25 * 1024 * 1024);
  const [maxDurationSeconds, setMaxDurationSeconds] = useState(300);
  const [transcribing, setTranscribing] = useState(false);
  const [recording, setRecording] = useState(false);
  const [translating, setTranslating] = useState(false);
  const [error, setError] = useState("");
  const [voiceError, setVoiceError] = useState("");
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [prompts, setPrompts] = useState<Record<string, string>>({});
  const [maxIterations, setMaxIterations] = useState(3);
  const [maxTokens, setMaxTokens] = useState(2000);
  const fileInput = useRef<HTMLInputElement>(null);
  const recordingStream = useRef<MediaStream | null>(null);
  const audioContext = useRef<AudioContext | null>(null);
  const recordingSource = useRef<MediaStreamAudioSourceNode | null>(null);
  const recordingProcessor = useRef<ScriptProcessorNode | null>(null);
  const recordingChunks = useRef<Float32Array[]>([]);
  const recordingSampleRate = useRef(44100);
  const recordingTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    fetch("/asr-status")
      .then((response) => response.ok ? response.json() : { enabled: false })
      .then((data) => {
        setAsrEnabled(data.enabled === true);
        if (typeof data.max_upload_bytes === "number") setMaxUploadBytes(data.max_upload_bytes);
        if (typeof data.max_duration_seconds === "number") setMaxDurationSeconds(data.max_duration_seconds);
      })
      .catch(() => setAsrEnabled(false));
    fetch("/prompt-defaults")
      .then((response) => {
        if (!response.ok) throw new Error("Prompt defaults are unavailable");
        return response.json();
      })
      .then((data) => setPrompts(data))
      .catch(() => setError("Unable to load the translation prompt settings."));
  }, []);

  const transcribeFile = async (file: File) => {
    setAudio(file);
    setError("");
    setVoiceError("");
    setTranscribing(true);
    try {
      setSourceText(await transcribe(file));
    } catch (transcriptionError) {
      setVoiceError(transcriptionError instanceof Error ? transcriptionError.message : "Transcription failed");
    } finally {
      setTranscribing(false);
    }
  };

  const handleRecord = async () => {
    if (recording) {
      if (recordingTimer.current) clearTimeout(recordingTimer.current);
      recordingProcessor.current?.disconnect();
      recordingSource.current?.disconnect();
      recordingStream.current?.getTracks().forEach((track) => track.stop());
      void audioContext.current?.close();
      recordingStream.current = null;
      const wav = encodeWav(recordingChunks.current, recordingSampleRate.current);
      const file = new File([wav], "recorded-speech.wav", { type: "audio/wav" });
      setRecording(false);
      void transcribeFile(file);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext) {
      setVoiceError("Audio recording is not supported by this browser. Upload an audio file instead.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recordingChunks.current = [];
      const context = new AudioContext();
      const source = context.createMediaStreamSource(stream);
      const processor = context.createScriptProcessor(4096, 1, 1);
      processor.onaudioprocess = (event) => recordingChunks.current.push(new Float32Array(event.inputBuffer.getChannelData(0)));
      source.connect(processor);
      processor.connect(context.destination);
      recordingStream.current = stream;
      audioContext.current = context;
      recordingSource.current = source;
      recordingProcessor.current = processor;
      recordingSampleRate.current = context.sampleRate;
      recordingTimer.current = setTimeout(() => {
        recordingProcessor.current?.disconnect();
        recordingSource.current?.disconnect();
        recordingStream.current?.getTracks().forEach((track) => track.stop());
        void audioContext.current?.close();
        const wav = encodeWav(recordingChunks.current, recordingSampleRate.current);
        setRecording(false);
        setVoiceError(`Recording stopped after ${maxDurationSeconds} seconds.`);
        void transcribeFile(new File([wav], "recorded-speech.wav", { type: "audio/wav" }));
      }, maxDurationSeconds * 1000);
      setVoiceError("");
      setRecording(true);
    } catch {
      setVoiceError("Microphone access was not granted. Upload an audio file instead.");
    }
  };

  const handleTranslate = async () => {
    if (!sourceText.trim() || !targetLanguage.trim()) {
      setError("Add source text and a target language before translating.");
      return;
    }
    setError("");
    setEvents([]);
    setTranslating(true);
    try {
      await translate({ source_language: sourceLanguage, target_language: targetLanguage, source_text: sourceText, instruction, ...prompts }, maxIterations, maxTokens, (event) => {
        setEvents((current) => [...current, event]);
      });
    } catch (translationError) {
      setError(translationError instanceof Error ? translationError.message : "Translation failed");
    } finally {
      setTranslating(false);
    }
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-lockup">
              <img src={logo} alt="AMD" />
              <span>SOLUTION BLUEPRINTS</span>
            </div>
            <div className="brand-copy">
              <strong>Agentic Translation</strong>
              <span>Translate speech and text with iterative AI critique and refinement.</span>
            </div>
          </div>
        </div>
      </header>

      <main className="workspace">
        <section className="main-column">
          <div className="language-row">
            <label>Source language<input value={sourceLanguage} onChange={(event) => setSourceLanguage(event.target.value)} placeholder="e.g. English" /></label>
            <label>Target language<input value={targetLanguage} onChange={(event) => setTargetLanguage(event.target.value)} placeholder="e.g. Spanish" /></label>
          </div>

          {asrEnabled === true && <section className="voice-card">
            <div className="card-heading"><div><div className="eyebrow">Voice input</div><h2>Record or upload speech</h2></div></div>
            <p className="voice-help">Record or upload speech and it will be transcribed automatically. Supported uploads: WAV, AIFF/AIFC, MP3, FLAC, and OGG. Review the transcript before translating. Uploads are limited to {Math.floor(maxUploadBytes / (1024 * 1024))} MiB and recordings to {maxDurationSeconds} seconds.</p>
            <div className="voice-controls">
                <div className="voice-step">
                  <span className="step-number">1</span>
                  <div className="step-content">
                    <strong>Add your voice</strong>
                    <span>Record here or choose an audio file</span>
                  </div>
                  <button className={`record-button ${recording ? "recording" : ""}`} onClick={handleRecord} title={recording ? "Click to stop recording and prepare the audio for transcription." : "Click to start recording. Click again when you finish speaking."} aria-label={recording ? "Stop recording" : "Start recording"}><span>{recording ? "■" : "●"}</span> {recording ? "Stop recording" : "Record"}</button>
                  <input ref={fileInput} hidden type="file" accept=".wav,.aif,.aiff,.aifc,.mp3,.flac,.ogg,audio/*" onChange={(event) => {
                    const selected = event.target.files?.[0];
                    if (!selected) {
                      setAudio(null);
                      return;
                    }
                    const extension = `.${selected.name.split(".").pop()?.toLowerCase()}`;
                    if (!allowedAudioExtensions.includes(extension)) {
                      setAudio(null);
                      setVoiceError("Unsupported audio format. Upload WAV, AIFF/AIFC, MP3, FLAC, or OGG audio.");
                      event.target.value = "";
                      return;
                    }
                    if (selected.size > maxUploadBytes) {
                      setAudio(null);
                      setVoiceError(`Audio uploads must be ${Math.floor(maxUploadBytes / (1024 * 1024))} MiB or smaller.`);
                      event.target.value = "";
                      return;
                    }
                    setVoiceError("");
                    void transcribeFile(selected);
                  }} />
                  <button className="file-button" onClick={() => fileInput.current?.click()}>Upload</button>
                </div>
                {voiceError && <div className="voice-error" role="alert" aria-live="polite">{voiceError}</div>}
                <div className="voice-step">
                  <span className="step-number">2</span>
                  <div className="step-content">
                    <strong>{transcribing ? "Transcribing audio" : audio ? "Transcript ready" : "Transcript"}</strong>
                    <span className="file-name">{audio ? audio.name : "Add audio first"}</span>
                  </div>
                  {transcribing && <span className="transcription-status" aria-live="polite"><span className="spinner" /> Uploading and identifying language with Qwen3-ASR…</span>}
                </div>
            </div>
          </section>}

          <label className="field-label">Source text<textarea value={sourceText} onChange={(event) => setSourceText(event.target.value)} placeholder="Transcribe your audio or add your text manually here…" /></label>
          <label className="field-label">Instructions<textarea className="instruction" value={instruction} onChange={(event) => setInstruction(event.target.value)} placeholder="Optional: preserve tone, use formal language, retain product names…" /></label>
          <details className="prompt-editor">
            <summary>Settings</summary>
            <div className="prompt-grid">
              {Object.entries(prompts).map(([key, value]) => (
                <label key={key}>{key.replaceAll("_", " ")}<textarea value={value} onChange={(event) => setPrompts((current) => ({ ...current, [key]: event.target.value }))} /></label>
              ))}
              <label>Max iterations<input type="number" min="1" max="10" value={maxIterations} onChange={(event) => setMaxIterations(Number(event.target.value))} /></label>
              <label>Max tokens per chunk<input type="number" min="500" value={maxTokens} onChange={(event) => setMaxTokens(Number(event.target.value))} /></label>
            </div>
          </details>
          {error && <div className="error">{error}</div>}
          <button className="translate-button" disabled={translating} onClick={handleTranslate}>{translating ? <><span className="spinner dark" /> Thinking and translating…</> : "Translate"}</button>
          <section className="activity-panel">
          <div className="agent-list">
            {events.length === 0 && <div className="empty-state">Your Action, Critique, Judge, and final translation results will appear here.</div>}
            {events.map((event, index) => <article className={`agent-event ${event.agent.toLowerCase().replaceAll(" ", "-")}`} key={`${event.agent}-${index}`}><div className="event-heading"><strong>{event.agent}</strong><span>{index + 1}</span></div><p>{event.content}</p></article>)}
          </div>
          </section>
        </section>
      </main>
    </div>
  );
}

export default App;
