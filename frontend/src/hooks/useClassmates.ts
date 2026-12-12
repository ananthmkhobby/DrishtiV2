"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { getToken } from "@/lib/api";
import type { RemotePlayer, SignalInfo } from "@/lib/neighbourhood3d";

/** A signal a buddy sent: one of the server's fixed list. `from` is the sender's connection id, the same id the street draws them with. */
export interface SignalIn { from: string; nick: string; code: string; emoji: string; label: string }

export type ClassmateStatus = "off" | "connecting" | "on" | "denied" | "replaced";

/** Where the presence server lives. Set NEXT_PUBLIC_WS_URL in production (wss://api.example.com/v1/neighbourhood/ws). */
function socketUrl(): string {
  const configured = process.env.NEXT_PUBLIC_WS_URL;
  if (configured) return configured;
  const api = process.env.NEXT_PUBLIC_API_URL;
  if (api && /^https?:/.test(api)) return api.replace(/^http/, "ws").replace(/\/+$/, "").replace(/\/v1$/, "") + "/v1/neighbourhood/ws"; // the API URL may or may not end in /v1
  const port = process.env.NEXT_PUBLIC_WS_PORT || "8000"; // the backend's port on whatever machine served this page (set it when the backend is not on 8000)
  return `${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.hostname}:${port}/v1/neighbourhood/ws`;
}

const MAX_RETRIES = 6;

/**
 * Real classmates on the street: presence only. Sends where this child is and whether they chose to be visible, and hands back the
 * classmates who are visible. There is nothing else to send or receive: no names, no messages.
 */
export function useClassmates(opts: { childId: string; enabled: boolean; visible: boolean; onPlayers: (p: RemotePlayer[]) => void; onSignal?: (s: SignalIn) => void }) {
  const { childId, enabled, visible, onPlayers, onSignal } = opts;
  const [signals, setSignals] = useState<SignalInfo[]>([]);
  const onSignalRef = useRef(onSignal);
  useEffect(() => { onSignalRef.current = onSignal; }, [onSignal]);
  const [status, setStatus] = useState<ClassmateStatus>("off");
  const [count, setCount] = useState(0);
  const [reason, setReason] = useState("");
  const ws = useRef<WebSocket | null>(null);
  const visibleRef = useRef(visible);
  const latest = useRef<{ x: number; z: number } | null>(null);
  const onPlayersRef = useRef(onPlayers);

  useEffect(() => { onPlayersRef.current = onPlayers; }, [onPlayers]);
  useEffect(() => {
    visibleRef.current = visible;
    if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify({ type: "visible", value: visible }));
  }, [visible]);

  useEffect(() => {
    if (!enabled) return;
    let closed = false;
    let retries = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    // Load balancers close a connection that stays silent for about a minute: say something small every 25 seconds.
    const beat = setInterval(() => { if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify({ type: "ping" })); }, 25000);

    const open = () => {
      const token = getToken("device");
      if (!token || closed) return;
      setStatus("connecting");
      let sock: WebSocket;
      try { sock = new WebSocket(socketUrl()); } catch { setStatus("off"); return; }
      ws.current = sock;
      sock.onopen = () => sock.send(JSON.stringify({ type: "hello", token, child_id: childId })); // the token goes in a message, never the URL
      sock.onmessage = (e) => {
        let m: { type?: string; players?: RemotePlayer[]; reason?: string; signals?: SignalInfo[] } & Partial<SignalIn>;
        try { m = JSON.parse(String(e.data)); } catch { return; }
        if (m.type === "welcome") {
          retries = 0;
          setStatus("on");
          if (Array.isArray(m.signals)) setSignals(m.signals);
          sock.send(JSON.stringify({ type: "visible", value: visibleRef.current }));
          if (latest.current) sock.send(JSON.stringify({ type: "move", ...latest.current }));
        } else if (m.type === "players" && Array.isArray(m.players)) {
          onPlayersRef.current(m.players);
          setCount(m.players.length);
        } else if (m.type === "signal" && typeof m.from === "string" && typeof m.emoji === "string") {
          onSignalRef.current?.({ from: m.from, nick: String(m.nick ?? ""), code: String(m.code ?? ""), emoji: m.emoji, label: String(m.label ?? "") });
        } else if (m.type === "denied") {
          closed = true; setStatus("denied"); setReason(m.reason ?? "");
        } else if (m.type === "replaced") {
          closed = true; setStatus("replaced");
        }
      };
      sock.onclose = () => {
        onPlayersRef.current([]); setCount(0);
        if (closed) return;
        setStatus("connecting");
        if (retries < MAX_RETRIES) timer = setTimeout(open, Math.min(15000, 1000 * 2 ** retries++));
        else setStatus("off");
      };
    };
    open();
    return () => {
      closed = true;
      if (timer) clearTimeout(timer);
      clearInterval(beat);
      try { ws.current?.send(JSON.stringify({ type: "bye" })); } catch { /* already closed */ }
      ws.current?.close();
      ws.current = null;
      onPlayersRef.current([]);
      setStatus("off"); setCount(0); setSignals([]);
    };
  }, [childId, enabled]);

  const move = useCallback((x: number, z: number) => {
    latest.current = { x, z };
    if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify({ type: "move", x, z }));
  }, []);

  const sendSignal = useCallback((code: string) => {
    if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify({ type: "signal", code }));
  }, []);

  return { status, count, reason, move, signals, sendSignal };
}
