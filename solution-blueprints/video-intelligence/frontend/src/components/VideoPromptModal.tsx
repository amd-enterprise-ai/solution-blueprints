// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useRef, useState } from "react";
import { api, errMsg, postJson, type Video } from "../api";
import { Modal } from "./ui";

const MAX = 2000;

type Props = {
  open: boolean;
  video: Video;
  onClose: () => void;
  // Called with the video the prompt was saved for, which may no longer be the open one;
  // the caller re-captions that video.
  onSaved: (videoId: string, prompt: string) => void;
  onFresh: (prompt: string) => void;
  toast: (msg: string) => void;
};

export default function VideoPromptModal({ open, video, onClose, onSaved, onFresh, toast }: Props) {
  const [text, setText] = useState("");
  const [original, setOriginal] = useState("");
  const [saving, setSaving] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  const textRef = useRef("");
  textRef.current = text;

  useEffect(() => {
    if (!open) return;
    // Opens at once with the copy the page holds, since waiting on the server makes the click
    // look ignored on a slow link. The server copy replaces it while nothing has been typed.
    const shown = video.video_prompt || "";
    setText(shown);
    setOriginal(shown.trim());
    area.current?.focus();
    let live = true;
    api<{ prompt?: string }>(`/api/videos/${video.id}/prompt`)
      .then((r) => {
        const fresh = r.prompt || "";
        if (!live || fresh === shown || textRef.current !== shown) return;
        setText(fresh);
        setOriginal(fresh.trim());
        onFresh(fresh);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
    // Only re-run when the dialog opens or the video changes.
  }, [open, video.id]);

  const len = text.trim().length;
  // maxlength only limits typing; text set any other way can still run over.
  const over = len > MAX;

  const save = async () => {
    const value = text.trim();
    const id = video.id;
    setSaving(true);
    try {
      const r = await postJson<{ prompt: string }>(`/api/videos/${id}/prompt`, { prompt: value });
      onSaved(id, r.prompt);
    } catch (e) {
      toast("Could not save the prompt: " + errMsg(e));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose}>
      <h2>Prompt for this video</h2>
      <p className="hint">
        Facts the models cannot work out from the frames alone: what the camera is looking at, what is normal there, and
        what counts as a problem. This is added to the prompt in Settings for this video's captions, summaries and answers.
        Saving re-captions the whole video.
      </p>
      <textarea
        ref={area}
        rows={7}
        maxLength={MAX}
        value={text}
        placeholder="e.g. A fixed camera looks down at a packing line. Boxes move from left to right. A box with a torn label is defective."
        onChange={(e) => setText(e.target.value)}
      />
      <div className={"hint counter" + (over ? " over" : "")}>{len} / {MAX}</div>
      <div className="row modal-actions">
        <button className="ghost push-left" onClick={() => { setText(""); area.current?.focus(); }}>Clear</button>
        <button className="ghost" onClick={onClose}>Cancel</button>
        <button className="primary" disabled={saving || over || text.trim() === original} onClick={save}>
          Save and reprocess
        </button>
      </div>
    </Modal>
  );
}
