"use client";
import { useEffect, useRef, useState } from "react";
import { parseStandCommand, type StandCommand } from "@/lib/standCommands";

interface Recognition {
  lang: string; continuous: boolean; interimResults: boolean;
  onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null;
  onend: (() => void) | null; onerror: ((e: { error?: string }) => void) | null;
  start(): void; stop(): void; abort(): void;
}

/**
 * Hands-free listening for a phone on a stand. Runs only while `active` (the student has pressed Start and has not paused
 * it) and stays quiet while Drishti is speaking, so it doesn't act on its own voice (while it speaks only "stop" is accepted, so the child can always cut it off). It uses the browser's own speech recognition
 * (on Chrome for Android the audio goes to Google for that, which is the cost of not pressing a button), and only
 * short exact phrases from standCommands.ts do anything. Nothing it hears is stored by Drishti.
 */
export function useCommandListener(active: boolean, paused: boolean, onCommand: (c: StandCommand) => void, talking = false, onSpeech?: (text: string) => void) {
  const [heard, setHeard] = useState("");
  const [error, setError] = useState<"" | "denied" | "unsupported">("");
  const [listening, setListening] = useState(false);
  const cb = useRef(onCommand);
  const talkingRef = useRef(talking);
  const say = useRef(onSpeech);
  useEffect(() => { cb.current = onCommand; talkingRef.current = talking; say.current = onSpeech; });
  const Ctor = typeof window !== "undefined"
    ? ((window as unknown as Record<string, unknown>).SpeechRecognition ?? (window as unknown as Record<string, unknown>).webkitSpeechRecognition) as (new () => Recognition) | undefined
    : undefined;
  const supported = !!Ctor;

  useEffect(() => {
    if (!active || paused || !Ctor) return;
    let live = true;
    let rec: Recognition | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const begin = () => {
      if (!live) return;
      rec = new Ctor();
      rec.lang = "en-IN";
      rec.continuous = true;
      rec.interimResults = false;
      rec.onresult = (e) => {
        for (let i = e.resultIndex; i < e.results.length; i++) {
          if (!e.results[i].isFinal) continue;
          const text = e.results[i][0].transcript.trim();
          if (!text) continue;
          setHeard(text);
          const cmd = parseStandCommand(text);
          if (cmd && (!talkingRef.current || cmd === "stop")) cb.current(cmd);
          else if (!cmd && !talkingRef.current && text.split(/\s+/).length >= 2) say.current?.(text);   // a spoken answer to Drishti's question   // while Drishti speaks, only "stop" counts (so it never reacts to its own voice)
        }
      };
      rec.onerror = (e) => { if (e.error === "not-allowed" || e.error === "service-not-allowed") { live = false; setError("denied"); } };
      rec.onend = () => { setListening(false); if (live) timer = setTimeout(begin, 400); }; // the browser ends sessions on its own: start again
      try { rec.start(); setListening(true); } catch { /* already running */ }
    };
    begin();
    return () => { live = false; clearTimeout(timer); setListening(false); try { rec?.abort(); } catch { /* ignore */ } };
  }, [active, paused, Ctor]);

  return { supported, listening, heard, error: (error || (supported ? "" : "unsupported")) as "" | "denied" | "unsupported" };
}
