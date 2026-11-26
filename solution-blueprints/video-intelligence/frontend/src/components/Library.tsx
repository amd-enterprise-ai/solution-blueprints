// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useRef, useState, type MouseEvent } from "react";
import type { Video } from "../api";
import { DeleteIcon, DownloadIcon, EditIcon } from "./ui";

type Props = {
  videos: Video[];
  currentId: string | null;
  onSelect: (v: Video) => void;
  onDownload: (v: Video) => void;
  onRename: (v: Video) => void;
  onDelete: (v: Video) => void;
  onUploaded: (rec: Video | null) => void;
  toast: (msg: string) => void;
};

export default function Library(props: Props) {
  const { videos, currentId, onSelect, onDownload, onRename, onDelete, onUploaded, toast } = props;
  const fileInput = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [upload, setUpload] = useState<{ name: string; pct: number } | null>(null);

  const uploadFile = (file: File) => {
    setUpload({ name: file.name, pct: 0 });
    const fd = new FormData();
    fd.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/videos");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) setUpload({ name: file.name, pct: Math.round((100 * e.loaded) / e.total) });
    };
    xhr.onload = () => {
      setUpload(null);
      if (xhr.status >= 200 && xhr.status < 300) {
        let rec: Video | null = null;
        try {
          rec = JSON.parse(xhr.responseText) as Video;
        } catch {
          rec = null;
        }
        toast(rec?.id ? "Uploaded: " + rec.name : "Uploaded");
        onUploaded(rec?.id ? rec : null);
      } else {
        let msg = xhr.statusText || "HTTP " + xhr.status;
        try {
          msg = JSON.parse(xhr.responseText).detail || msg;
        } catch {
          /* keep the status text */
        }
        toast("Upload failed: " + msg);
      }
    };
    xhr.onerror = () => {
      setUpload(null);
      toast("Upload failed");
    };
    xhr.send(fd);
  };

  const stop = (e: MouseEvent, fn: () => void) => {
    e.stopPropagation();
    fn();
  };

  return (
    <aside className="sidebar">
      <div className="sidebar-scroll">
        <div
          className={"uploader" + (drag ? " drag" : "")}
          onClick={() => fileInput.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            setDrag(true);
          }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDrag(false);
            const f = e.dataTransfer.files[0];
            if (f) uploadFile(f);
          }}
        >
          <div className="big">{upload ? "Uploading " + upload.name : "Drop a video or click to upload"}</div>
          <div className="small">mp4 / mov / webm</div>
          {upload && (
            <div>
              <div className="uprog">
                <div className="uprog-bar" style={{ width: upload.pct + "%" }} />
              </div>
              <div className="small" style={{ marginTop: 6 }}>{upload.pct < 100 ? upload.pct + "%" : "Finalizing\u2026"}</div>
            </div>
          )}
          <input
            ref={fileInput}
            type="file"
            accept="video/*"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) uploadFile(f);
              e.target.value = "";
            }}
          />
        </div>
        <div className="eyebrow seclabel">Videos</div>
        <div className="vlist">
          {!videos.length && <div className="empty">No videos yet</div>}
          {videos.map((v) => (
            <div key={v.id} className={"vcard" + (v.id === currentId ? " active" : "")} onClick={() => onSelect(v)}>
              <img
                src={`/api/videos/${v.id}/thumbnail`}
                alt=""
                onError={(e) => (e.currentTarget.style.visibility = "hidden")}
              />
              <div className="vinfo">
                <div className="vname">{v.name}</div>
                <div className="vmeta">
                  {v.duration.toFixed(0)}s{!v.chunk_seconds && <> &middot; <span className="accent">indexing&hellip;</span></>}
                </div>
              </div>
              <div className="vacts">
                <button className="vact dl" title="Download" onClick={(e) => stop(e, () => onDownload(v))}><DownloadIcon /></button>
                <button className="vact edit" title="Rename" onClick={(e) => stop(e, () => onRename(v))}><EditIcon /></button>
                <button className="vact del" title="Delete" onClick={(e) => stop(e, () => onDelete(v))}><DeleteIcon /></button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </aside>
  );
}
