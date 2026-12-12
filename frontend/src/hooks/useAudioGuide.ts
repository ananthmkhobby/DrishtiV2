"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { canSpeak, chime, DEFAULTS, hush, loadSettings, ping, pingGap, recognitionCtor, saveSettings, speak, stampSound, unlock, type AudioSettings } from "@/lib/audioGuide";

/**
 * The street you can hear and talk to. Three switches, all off until the child (or a grown-up) turns them on, and remembered on this device:
 *   voice  - directions, stories and questions are read out loud
 *   cues   - a ping from the place you are heading for: quicker as you near it, and from the left or right
 *   mic    - say a few short things ("take me to the library"); matched on the device against a fixed list, never sent to us or to an AI
 * Everything said is also on the screen, so none of this is the only way to do anything.
 */
export function useAudioGuide({ target, onHeard }: { target: { distance: number; bearing: number } | null; onHeard: (said: string) => void }) {
  const [settings, setSettings] = useState<AudioSettings>(DEFAULTS);
  const [listening, setListening] = useState(false);
  const [heard, setHeard] = useState("");
  const [supports] = useState(() => (typeof window === "undefined" ? { speech: false, mic: false } : { speech: canSpeak(), mic: !!recognitionCtor() }));
  const s = useRef(settings);
  const t = useRef(target);
  const hearRef = useRef(onHeard);
  useEffect(() => { s.current = settings; t.current = target; hearRef.current = onHeard; });
  // remembered settings are read after mount (the server render has none)
  useEffect(() => { const saved = loadSettings(); setSettings(saved); }, []); // eslint-disable-line react-hooks/set-state-in-effect -- localStorage can only be read in the browser, after mount

  const update = useCallback((patch: Partial<AudioSettings>) => {
    unlock(); // the tap that turns it on is what lets the browser play sound
    setSettings((cur) => { const next = { ...cur, ...patch }; saveSettings(next); return next; });
    if (patch.voice === false) hush();
  }, []);

  const say = useCallback((text: string, opts?: { queue?: boolean; force?: boolean }) => {
    if (s.current.voice || opts?.force) speak(text, opts);
  }, []);
  const quiet = useCallback(() => hush(), []);
  const arrive = useCallback(() => { if (s.current.cues) chime(); }, []);
  const stamp = useCallback(() => { if (s.current.cues) stampSound(); }, []);

  // the beacon ping: re-scheduled as the distance changes, so it quickens as the child gets close
  const gap = target ? pingGap(target.distance) : 0;
  useEffect(() => {
    if (!settings.cues || !target) return;
    const tick = () => { const cur = t.current; if (cur) ping(cur.distance, cur.bearing); };
    tick();
    const id = setInterval(tick, gap);
    return () => clearInterval(id);
  }, [settings.cues, !!target, gap]); // eslint-disable-line react-hooks/exhaustive-deps -- the latest distance and bearing are read from a ref on each ping

  const rec = useRef<{ abort(): void } | null>(null);
  const listen = useCallback(() => {
    const C = recognitionCtor();
    if (!C || rec.current) return;
    hush();
    const r = new C();
    r.lang = "en-IN"; r.interimResults = false; r.maxAlternatives = 1; r.continuous = false;
    r.onresult = (e) => { const said = e.results[0]?.[0]?.transcript ?? ""; setHeard(said); hearRef.current(said); };
    r.onend = () => { rec.current = null; setListening(false); };
    r.onerror = () => { rec.current = null; setListening(false); };
    rec.current = r; setListening(true); setHeard("");
    try { r.start(); } catch { rec.current = null; setListening(false); }
  }, []);
  useEffect(() => () => { rec.current?.abort(); hush(); }, []);

  return { settings, update, supports, say, quiet, arrive, stamp, listen, listening, heard };
}
