// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import amdLogo from "./assets/AMD_E_Wh_RGB.png";
import {
  askAgentStream,
  clearKnowledgeBase,
  Citation,
  createCollection,
  deleteCollection,
  listCollectionDocuments,
  listCollections,
  uploadDocuments,
  type AgentEvent,
} from "./api";

type DocumentItem = { id: string; name: string; size?: number; chunks?: number; status: "Ready" | "Indexing" };
type Collection = { id: string; name: string; documents: DocumentItem[] };
type Message = { role: "user" | "assistant"; text: string; citations?: Citation[]; pending?: boolean };
type UploadStage = { stage: string; message: string; done?: boolean };

const DEFAULT_COLLECTION_ID = "default";

function displayCollectionName(id: string) {
  if (id === "default" || id === "rag_collection") return "Default";
  return id;
}

function citationValue(citation: Citation, key: "document" | "page" | "chunk"): string | number | null {
  const metadata = citation.metadata || {};
  if (key === "page" && (citation.page_start !== undefined || metadata.page_start !== undefined)) {
    const start = citation.page_start ?? metadata.page_start;
    const end = citation.page_end ?? metadata.page_end ?? start;
    const displayStart = typeof start === "number" ? start + 1 : start;
    const displayEnd = typeof end === "number" ? end + 1 : end;
    if (displayStart === undefined || displayStart === null || displayStart === "—") return null;
    return displayStart === displayEnd ? (displayStart as string | number) : `${displayStart}-${displayEnd}`;
  }
  const value = citation[key] !== undefined
    ? citation[key]
    : citation[key === "document" ? "source" : key] ?? metadata[key] ?? metadata[key === "document" ? "source" : key];
  if (key === "page") {
    if (value === undefined || value === null || value === "undefined") return null;
    if (typeof value === "number") return value + 1;
  }
  if (key === "chunk" && typeof value === "string" && value.length > 80) return null;
  if (typeof value === "string" || typeof value === "number") return value;
  return value == null ? null : String(value);
}

function citationText(citation: Citation) {
  const metadata = citation.metadata || {};
  const text = citation.text ?? citation.chunk ?? metadata.text ?? metadata.chunk_text ?? metadata.content;
  return typeof text === "string" && text.trim() ? text : "No chunk text available.";
}

function citationHeader(citation: Citation) {
  const file = String(citationValue(citation, "document") || "unknown");
  const page = citationValue(citation, "page");
  const cid = citation.citation_id || citation.id;
  const parts = [file];
  if (page !== null && page !== undefined) parts.push(`page: ${page}`);
  if (cid) parts.push(cid);
  return parts.join(" · ");
}

function traceMessage(event: AgentEvent): string | null {
  const data = event.data || {};
  if (event.type === "error") return String(data.message || "Something went wrong");
  if (data.event === "status") {
    const nested = (data.data as Record<string, unknown>) || {};
    return String(nested.message || data.message || "");
  }
  if (data.event === "retrieval") {
    const nested = (data.data as Record<string, unknown>) || {};
    return String(nested.query || "Retrieved context");
  }
  if (data.event === "grader") {
    const nested = (data.data as Record<string, unknown>) || {};
    return String(nested.reason || "Graded retrieved context");
  }
  if (data.event === "completeness") {
    const nested = (data.data as Record<string, unknown>) || {};
    return `Completeness: ${String(nested.verdict || "unknown")}`;
  }
  if (data.event === "reflection") {
    const nested = (data.data as Record<string, unknown>) || {};
    return String(nested.suggestion || "Planning next search");
  }
  if (typeof data.message === "string") return data.message;
  return null;
}

function stageFromEvent(event: AgentEvent): UploadStage | null {
  const data = event.data || {};
  const nested = (data.data as Record<string, unknown>) || {};
  const stage = String(nested.stage || "");
  const message = String(nested.message || data.message || "");
  if (!stage && !message) return null;
  return { stage: stage || "status", message, done: stage === "complete" || event.type === "final" };
}

export default function App() {
  const [collections, setCollections] = useState<Collection[]>([
    { id: DEFAULT_COLLECTION_ID, name: "Default", documents: [] },
  ]);
  const [selectedId, setSelectedId] = useState(DEFAULT_COLLECTION_ID);
  const [selectedCollections, setSelectedCollections] = useState([DEFAULT_COLLECTION_ID]);
  const [messages, setMessages] = useState<Message[]>([]);
  const [question, setQuestion] = useState("");
  const [activity, setActivity] = useState<string[]>([]);
  const [uploadStages, setUploadStages] = useState<UploadStage[]>([]);
  const [asking, setAsking] = useState(false);
  const [rightTab, setRightTab] = useState<"activity" | "settings">("activity");
  const [temperature, setTemperature] = useState(0);
  const [topK, setTopK] = useState(6);
  const [maxSearches, setMaxSearches] = useState(3);
  const [chunkSize, setChunkSize] = useState(300);
  const [chunkOverlap, setChunkOverlap] = useState(60);
  const [chunkSettingsOpen, setChunkSettingsOpen] = useState(true);
  const [questionSettingsOpen, setQuestionSettingsOpen] = useState(true);
  const [newCollection, setNewCollection] = useState("");
  const [expandedCitation, setExpandedCitation] = useState<string | null>(null);
  const [leftWidth, setLeftWidth] = useState(300);
  const [rightWidth, setRightWidth] = useState(320);
  const inputRef = useRef<HTMLInputElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const leftDrag = useRef<{ x: number; width: number } | null>(null);
  const rightDrag = useRef<{ x: number; width: number } | null>(null);

  const selected = collections.find((item) => item.id === selectedId) || collections[0];
  const selectedCount = useMemo(() => selectedCollections.length, [selectedCollections]);
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, asking]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const names = await listCollections();
        if (cancelled) return;
        const loaded = (names.length ? names : [DEFAULT_COLLECTION_ID]).map((name) => ({
          id: name,
          name: displayCollectionName(name),
          documents: [] as DocumentItem[],
        }));
        const withDocs = await Promise.all(
          loaded.map(async (collection) => {
            try {
              const documents = await listCollectionDocuments(collection.id);
              return {
                ...collection,
                documents: documents.map((doc) => ({
                  id: `${collection.id}:${doc.name}`,
                  name: doc.name,
                  chunks: doc.chunks,
                  status: "Ready" as const,
                })),
              };
            } catch {
              return collection;
            }
          }),
        );
        if (cancelled) return;
        setCollections(withDocs);
        setSelectedId(withDocs[0].id);
        setSelectedCollections(withDocs.map((item) => item.id));
      } catch {
        // Keep the Agent pad reserved for question-processing events.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const pushActivity = (message: string) => {
    if (!message.trim()) return;
    setActivity((current) => [message, ...current.filter((item) => item !== message)].slice(0, 24));
  };

  const addCollection = async () => {
    const name = newCollection.trim();
    if (!name) return;
    const id = name.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-|-$/g, "").slice(0, 63);
    if (!id) return;
    if (collections.some((item) => item.id === id)) {
      return;
    }
    try {
      await createCollection(id, chunkSize, chunkOverlap);
    } catch {
      return;
    }
    const item = { id, name: displayCollectionName(id), documents: [] as DocumentItem[] };
    setCollections((current) => [...current, item]);
    setSelectedId(item.id);
    setSelectedCollections((current) => [...current, item.id]);
    setNewCollection("");
  };

  const removeCollection = async (collection: Collection) => {
    if (collections.length === 1) {
      return;
    }
    if (!window.confirm(`Delete folder "${collection.name}" and all its indexed documents?`)) return;
    try {
      await deleteCollection(collection.id);
      const remaining = collections.filter((item) => item.id !== collection.id);
      const nextSelectedId = selectedId === collection.id ? remaining[0]?.id : selectedId;
      setCollections(remaining);
      setSelectedId(nextSelectedId || "");
      setSelectedCollections((current) => {
        const next = current.filter((id) => id !== collection.id);
        return next.length > 0 ? next : nextSelectedId ? [nextSelectedId] : [];
      });
    } catch {
      // Folder errors are handled by the collection controls, not the Agent pad.
    }
  };

  const refreshDocuments = async (collectionId: string) => {
    try {
      const documents = await listCollectionDocuments(collectionId);
      setCollections((current) =>
        current.map((item) =>
          item.id === collectionId
            ? {
                ...item,
                documents: documents.map((doc) => ({
                  id: `${collectionId}:${doc.name}`,
                  name: doc.name,
                  chunks: doc.chunks,
                  status: "Ready" as const,
                })),
              }
            : item,
        ),
      );
    } catch {
      // Keep optimistic local state if listing fails.
    }
  };

  const handleFiles = async (files: FileList | null) => {
    if (!files?.length) return;
    const incoming = Array.from(files).map((file) => ({
      id: crypto.randomUUID(),
      name: file.name,
      size: file.size,
      status: "Indexing" as const,
    }));
    setCollections((current) =>
      current.map((item) => (item.id === selectedId ? { ...item, documents: [...item.documents, ...incoming] } : item)),
    );
    setUploadStages([{ stage: "uploading", message: "Starting upload..." }]);
    setRightTab("activity");
    try {
      await uploadDocuments(Array.from(files), selected.id, chunkSize, chunkOverlap, (event) => {
        const stage = stageFromEvent(event);
        if (stage) {
          setUploadStages((current) => {
            const without = current.filter((item) => item.stage !== stage.stage);
            return [...without.map((item) => ({ ...item, done: true })), stage];
          });
        }
      });
      await refreshDocuments(selected.id);
    } catch (error) {
      setUploadStages((current) => [
        ...current,
        {
          stage: "failed",
          message: error instanceof Error ? error.message : "Upload failed",
          done: true,
        },
      ]);
    }
  };

  const clearKb = async () => {
    try {
      await clearKnowledgeBase();
      setCollections((current) => current.map((item) => ({ ...item, documents: [] })));
      setUploadStages([]);
    } catch (error) {
      setUploadStages([{ stage: "failed", message: error instanceof Error ? error.message : "Clear failed", done: true }]);
    }
  };

  const submit = async () => {
    const text = question.trim();
    if (!text || asking) return;
    setQuestion("");
    setAsking(true);
    setMessages((current) => [...current, { role: "user", text }, { role: "assistant", text: "", pending: true }]);
    setActivity([]);
    pushActivity("Starting retrieval");
    try {
      const result = await askAgentStream(
        text,
        { collections: selectedCollections, temperature, top_k: topK, max_searches: maxSearches },
        (event) => {
          const message = traceMessage(event);
          if (message) pushActivity(message);
        },
      );
      const citations = result.citations || [];
      setMessages((current) => {
        const next = [...current];
        next[next.length - 1] = {
          role: "assistant",
          text: result.answer || result.result || "No answer returned.",
          citations,
        };
        return next;
      });
      pushActivity(`Retrieved ${result.retrieval_stats?.chunks ?? citations.length} source chunk(s)`);
      pushActivity("Answer synthesized");
    } catch (error) {
      setMessages((current) => {
        const next = [...current];
        next[next.length - 1] = {
          role: "assistant",
          text: error instanceof Error ? error.message : "Request failed.",
        };
        return next;
      });
      pushActivity("Agent request failed");
    } finally {
      setAsking(false);
    }
  };

  const startLeftResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    leftDrag.current = { x: event.clientX, width: leftWidth };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const resizeLeft = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!leftDrag.current) return;
    setLeftWidth(Math.max(240, Math.min(480, leftDrag.current.width + event.clientX - leftDrag.current.x)));
  };
  const stopLeftResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    leftDrag.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  const startRightResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    rightDrag.current = { x: event.clientX, width: rightWidth };
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const resizeRight = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!rightDrag.current) return;
    setRightWidth(Math.max(260, Math.min(520, rightDrag.current.width - (event.clientX - rightDrag.current.x))));
  };
  const stopRightResize = (event: ReactPointerEvent<HTMLDivElement>) => {
    rightDrag.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-lockup">
            <img className="brand-logo" src={amdLogo} alt="AMD" />
            <span>SOLUTION BLUEPRINTS</span>
          </div>
          <div className="brand-copy">
            <strong>Agentic RAG</strong>
            <span>Upload documents, search your knowledge base, and get grounded answers.</span>
          </div>
        </div>
        <div className="health"><i /> System operational</div>
      </header>
      <main className="workspace" style={{ gridTemplateColumns: `${leftWidth}px 6px minmax(420px, 1fr) 6px ${rightWidth}px` }}>
        <aside className="sidebar">
          <div className="sidebar-scroll">
            <div className="eyebrow">Knowledge Base</div>
            <div className="section-heading">
              <h2>Folders</h2>
              <button className="icon-button" title="Create folder" onClick={() => document.getElementById("new-collection")?.focus()}>＋</button>
            </div>
            <p className="help-text">
              A folder can contain multiple documents. Upload files into a folder, then select which folders the agent may search when answering.
            </p>
            <div className="collection-list">
              {collections.map((item) => (
                <div
                  key={item.id}
                  className={`collection ${item.id === selectedId ? "active" : ""}`}
                  onClick={() => setSelectedId(item.id)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") setSelectedId(item.id);
                  }}
                  role="button"
                  tabIndex={0}
                >
                  <span className="collection-icon">▦</span>
                  <span>{item.name}</span>
                  <b>{item.documents.length}</b>
                  <button
                    className="delete-collection"
                    type="button"
                    title={`Delete ${item.name}`}
                    aria-label={`Delete ${item.name}`}
                    onClick={(event) => {
                      event.stopPropagation();
                      void removeCollection(item);
                    }}
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
            <div className="new-collection">
              <input
                id="new-collection"
                value={newCollection}
                onChange={(event) => setNewCollection(event.target.value)}
                onKeyDown={(event) => event.key === "Enter" && addCollection()}
                placeholder="New folder name"
              />
              <button onClick={addCollection}>Create</button>
            </div>

            <div className="eyebrow document-label">{selected.name} documents</div>
            <div className="documents">
              {selected.documents.length === 0 ? (
                <div className="empty-state">No documents yet.<br />Upload files to get started.</div>
              ) : (
                selected.documents.map((doc) => (
                  <div className="document" key={doc.id}>
                    <span>▤</span>
                    <div>
                      <strong>{doc.name}</strong>
                      <small>
                        {doc.chunks ? `${doc.chunks} chunks · ` : ""}
                        {doc.size ? `${(doc.size / 1024).toFixed(1)} KB · ` : ""}
                        {doc.status}
                      </small>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
          <div className="sidebar-footer">
            <div className="sidebar-actions">
              <button className="primary" onClick={() => inputRef.current?.click()}>＋ Upload documents</button>
              <button className="secondary" onClick={clearKb}>Clear knowledge base</button>
              <input ref={inputRef} hidden type="file" multiple accept=".pdf,.txt" onChange={(event) => handleFiles(event.target.files)} />
            </div>
          </div>
        </aside>

        <div
          className="panel-resizer"
          onPointerDown={startLeftResize}
          onPointerMove={resizeLeft}
          onPointerUp={stopLeftResize}
          onPointerCancel={stopLeftResize}
        />

        <section className="chat-panel">
          <div className="chat-header">
            <div>
              <div className="eyebrow">Ask your knowledge base</div>
              <h1>How can I help?</h1>
              <p>Answers are grounded in the documents you select.</p>
            </div>
            <div className="selection-pill">{selectedCount} folder{selectedCount !== 1 ? "s" : ""}</div>
          </div>
          <div className="messages">
            {messages.length === 0 ? (
              <div className="welcome">
                <h2>Start a conversation</h2>
                <p>Ask a question about your documents. Sources appear beside the answer for inspection.</p>
              </div>
            ) : (
              messages.map((message, index) => (
                <article className={`message ${message.role}`} key={`${message.role}-${index}`}>
                  <div className="avatar">{message.role === "user" ? "You" : "AR"}</div>
                  <div className="message-body">
                    <div className="message-label">
                      {message.role === "user" ? "You" : "Agentic RAG"}
                      {message.pending && <span className="inline-loading" aria-label="Loading" />}
                    </div>
                    {message.pending ? (
                      <p className="pending-copy">Searching selected folders…</p>
                    ) : message.role === "assistant" ? (
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{message.text}</ReactMarkdown>
                    ) : (
                      <p>{message.text}</p>
                    )}
                    {message.citations && message.citations.length > 0 && (
                      <div className="citations">
                        <div className="citation-title">Sources · {message.citations.length}</div>
                        {message.citations.map((citation, citationIndex) => (
                          <div className="citation-wrapper" key={citation.citation_id || citation.id || citationIndex}>
                            <button
                              className={`citation ${expandedCitation === (citation.citation_id || citation.id) ? "selected" : ""}`}
                              type="button"
                              onClick={() => {
                                const citationKey = citation.citation_id || citation.id || `${index}-${citationIndex}`;
                                setExpandedCitation((current) => current === citationKey ? null : citationKey);
                              }}
                            >
                              <span className="citation-number">{citationIndex + 1}</span>
                              <span>
                                <strong>{citationHeader(citation)}</strong>
                                <small>{citationText(citation).slice(0, 140)}{citationText(citation).length > 140 ? "…" : ""}</small>
                              </span>
                            </button>
                            {expandedCitation === (citation.citation_id || citation.id || `${index}-${citationIndex}`) && (
                              <div className="citation-expanded">
                                <div className="chunk-label">Chunk text</div>
                                <p>{citationText(citation)}</p>
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </article>
              ))
            )}
            <div ref={messagesEndRef} />
          </div>
          <div className="composer">
            <textarea
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  void submit();
                }
              }}
              placeholder="Ask a question about your selected documents…"
              rows={2}
              disabled={asking}
            />
            <button className="send" onClick={() => void submit()} disabled={!question.trim() || asking}>↑</button>
            <div className="composer-hint">Enter to send · Shift + Enter for new line</div>
          </div>
        </section>

        <div
          className="panel-resizer"
          onPointerDown={startRightResize}
          onPointerMove={resizeRight}
          onPointerUp={stopRightResize}
          onPointerCancel={stopRightResize}
        />

        <aside className="right-panel">
          <div className="right-tabs">
            <button className={rightTab === "activity" ? "active" : ""} onClick={() => setRightTab("activity")}>Activity</button>
            <button className={rightTab === "settings" ? "active" : ""} onClick={() => setRightTab("settings")}>Settings</button>
          </div>
          <div className="right-panel-scroll">
            {rightTab === "settings" && (
            <>
            <div className="panel-block">
              <div className="section-heading">
                <h2>Uploading settings</h2>
                <button
                  className="collapse-button"
                  type="button"
                  aria-expanded={chunkSettingsOpen}
                  onClick={() => setChunkSettingsOpen((open) => !open)}
                >
                  {chunkSettingsOpen ? "Hide" : "Show"}
                </button>
              </div>
              {chunkSettingsOpen && (
                <div className="chunk-settings">
                  <label>
                    <span>Chunk size <em>Tokens per chunk when splitting documents</em></span>
                    <strong>{chunkSize}</strong>
                  </label>
                  <input type="range" min="100" max="1000" step="20" value={chunkSize} onChange={(event) => setChunkSize(Number(event.target.value))} />
                  <label>
                    <span>Chunk overlap <em>Shared tokens between neighboring chunks</em></span>
                    <strong>{chunkOverlap}</strong>
                  </label>
                  <input type="range" min="0" max={Math.max(0, chunkSize - 1)} step="10" value={chunkOverlap} onChange={(event) => setChunkOverlap(Number(event.target.value))} />
                </div>
              )}
            </div>
            <div className="panel-block">
              <div className="section-heading">
                <h2>Question settings</h2>
                <button
                  className="collapse-button"
                  type="button"
                  aria-expanded={questionSettingsOpen}
                  onClick={() => setQuestionSettingsOpen((open) => !open)}
                >
                  {questionSettingsOpen ? "Hide" : "Show"}
                </button>
              </div>
              {questionSettingsOpen && <div className="settings">
                <label className="setting-label">
                  <span>Selected folders <em>Which document sets the agent may search</em></span>
                  <span className="field-value">{selectedCount}</span>
                </label>
                <div className="checks">
                  {collections.map((item) => (
                    <label key={item.id}>
                      <input
                        type="checkbox"
                        checked={selectedCollections.includes(item.id)}
                        onChange={(event) =>
                          setSelectedCollections((current) =>
                            event.target.checked ? [...current, item.id] : current.filter((id) => id !== item.id),
                          )
                        }
                      />
                      {item.name}
                    </label>
                  ))}
                </div>
                <label className="setting-label">
                  <span>Temperature <em>Higher values make answers more varied</em></span>
                  <span className="field-value">{temperature.toFixed(1)}</span>
                </label>
                <input type="range" min="0" max="1" step="0.1" value={temperature} onChange={(event) => setTemperature(Number(event.target.value))} />
                <label className="setting-label">
                  <span>Chunks per search <em>How many document chunks to retrieve each time</em></span>
                  <span className="field-value">{topK}</span>
                </label>
                <input type="range" min="1" max="20" value={topK} onChange={(event) => setTopK(Number(event.target.value))} />
                <label className="setting-label">
                  <span>Max search attempts <em>How many times the agent may search for one question</em></span>
                  <span className="field-value">{maxSearches}</span>
                </label>
                <input type="range" min="1" max="8" value={maxSearches} onChange={(event) => setMaxSearches(Number(event.target.value))} />
              </div>}
            </div>
            </>
            )}

            {rightTab === "activity" && (
            <>
            <div className="panel-block activity-block">
              <div className="section-heading">
                <h2>Agent pad</h2>
                <span className="live">{asking ? "● LIVE" : "IDLE"}</span>
              </div>
              <div className="activity">
                {activity.length === 0 ? (
                  <span className="muted">Agent steps will appear here while a question is processed.</span>
                ) : (
                  [...activity].reverse().map((item, index, list) => (
                    <div className="activity-item" key={`${item}-${index}`}>
                      <span className={index === list.length - 1 && asking ? "pulse" : "activity-dot"} />
                      {item}
                    </div>
                  ))
                )}
              </div>
            </div>
            <div className="panel-block">
              <div className="upload-activity">
                <div className="upload-activity-title">Upload activity</div>
                {uploadStages.length === 0 ? (
                  <span className="muted">Upload stages will appear here.</span>
                ) : (
                  uploadStages.map((item) => (
                    <div className={`upload-stage ${item.done ? "done" : "active"}`} key={`${item.stage}-${item.message}`}>
                      <span className={item.done ? "activity-dot" : "pulse"} />
                      <div>
                        <strong>{item.stage}</strong>
                        <small>{item.message}</small>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
            </>
            )}
          </div>
        </aside>
      </main>
    </div>
  );
}
