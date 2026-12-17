// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { HlsConfig } from "hls.js";

// Live video transport, chosen at build time via VITE_VIDEO_TRANSPORT.
//   "hls"    (default) - HLS over the single gateway HTTP port. Works through reverse
//                        proxies and tunnels where the WebRTC media port is unreachable.
//   "webrtc"           - WebRTC/WHEP for lowest latency on direct or LAN access, with
//                        automatic HLS fallback if the media path cannot connect.
export const VIDEO_TRANSPORT = (import.meta.env.VITE_VIDEO_TRANSPORT as string) || "hls";

// No STUN servers: ICE runs over TCP through the gateway's stream proxy with host
// candidates, and an unreachable STUN server stalls ICE gathering on isolated networks.
export const ICE_SERVERS: RTCIceServer[] = [];

// fmp4 (not low-latency) HLS via MediaMTX CDN mode. Retries are generous so playback
// rides out a pipeline or MediaMTX restart, while playlists briefly return errors.
export const HLS_CONFIG: Partial<HlsConfig> = {
  lowLatencyMode: false,
  // Three 1 s segments behind the live edge, the usual HLS margin, so one slow segment
  // fetch does not stall playback. Lowering it cuts latency at the cost of more hitches.
  liveSyncDuration: 3,
  liveMaxLatencyDuration: 8,
  maxBufferLength: 15,
  backBufferLength: 6,
  manifestLoadingMaxRetry: 10,
  manifestLoadingRetryDelay: 1000,
  levelLoadingMaxRetry: 10,
  levelLoadingRetryDelay: 1000,
  fragLoadingMaxRetry: 10,
  fragLoadingRetryDelay: 1000,
};

// Both paths point at the same MediaMTX stream, e.g.
// /webrtc/cam1_paired/whep -> /hls/cam1_paired/index.m3u8.
export function hlsUrlFromWhep(whepUrl: string): string {
  const path = whepUrl.replace("/webrtc/", "/hls/").replace(/\/whep$/, "/index.m3u8");
  return new URL(path, window.location.origin).toString();
}
