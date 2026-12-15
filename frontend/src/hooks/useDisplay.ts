"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { getToken, displayClaim, displayDisconnect, displayNearby, displayPing, displayPublish, displayStatus, type DisplayStatus, type NearbyScreen } from "@/lib/api";

const NONE: DisplayStatus = { claimed: false, connected: false, receiver_age_s: null };

/**
 * Connect, the phone's side: pair with a TV or laptop that shows the question, and tell it what to show. The phone stays the camera,
 * microphone and speaker; the screen only displays. Nothing is sent until a screen has been claimed with its code.
 */
export function useDisplayLink(stationId: string, enabled: boolean) {
  const [status, setStatus] = useState<DisplayStatus>(NONE);
  const [error, setError] = useState("");
  const [nearby, setNearby] = useState<NearbyScreen[]>([]);
  const [elsewhere, setElsewhere] = useState(false);   // a screen is waiting, but not on this phone's network
  const linked = status.claimed;

  const refresh = useCallback(async () => {
    try { setStatus(await displayStatus(stationId)); } catch { /* keep the last known state */ }
  }, [stationId]);

  useEffect(() => {
    if (!enabled) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- reads the server's state once, then every few seconds
    void refresh();
    const t = setInterval(() => void refresh(), 5000);
    return () => clearInterval(t);
  }, [enabled, refresh]);

  // The phone says it is still here, so the screen does not clear the child's work.
  useEffect(() => {
    if (!linked) return;
    const t = setInterval(() => void displayPing(stationId).catch(() => undefined), 10000);
    return () => clearInterval(t);
  }, [linked, stationId]);

  const linkedRef = useRef(false);
  const tokenRef = useRef<string | null>(null);
  useEffect(() => { linkedRef.current = linked; if (linked) tokenRef.current = getToken("station"); }, [linked]);
  // Leaving the page ends the session on the screen: it clears and is cut off.
  useEffect(() => () => { if (linkedRef.current) void displayDisconnect(stationId, tokenRef.current).catch(() => undefined); }, [stationId]);

  // Screens waiting on this phone's own network: offered for one tap, so nobody types a code. Looked up while the setup card is open.
  useEffect(() => {
    if (!enabled || linked) return;
    let live = true;
    const look = () => displayNearby(stationId).then((r) => { if (live) { setNearby(r.screens); setElsewhere(!!r.elsewhere); } }).catch(() => undefined);
    lookRef.current = () => void look();
    void look();
    const t = setInterval(() => void look(), 4000);
    return () => { live = false; clearInterval(t); };
  }, [enabled, linked, stationId]);

  const lookRef = useRef<() => void>(() => undefined);
  const lookAgain = useCallback(() => lookRef.current(), []);

  const connect = useCallback(async (how: { code: string } | { receiver_id: string }) => {
    setError("");
    try { await displayClaim(stationId, how); await refresh(); return true; }
    catch (e) { setError(e instanceof Error ? e.message : "That didn't work."); return false; }
  }, [stationId, refresh]);
  const claim = useCallback((code: string) => connect({ code: code.trim() }), [connect]);
  const claimNearby = useCallback((id: string) => connect({ receiver_id: id }), [connect]);

  const publish = useCallback((type: string, payload: Record<string, unknown> = {}) => {
    if (!linked) return;
    void displayPublish(stationId, type, payload).catch(() => undefined);   // a refusal (for example an assessment) simply shows nothing
  }, [linked, stationId]);

  return { status, linked, claim, claimNearby, nearby, elsewhere, lookAgain, publish, error };
}
