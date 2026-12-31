"use client";
import { useCallback, useEffect, useRef, useState } from "react";

const TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"];

/** Record a spoken question. start() asks for the microphone; stop() returns the recording (or null). */
export function useRecorder() {
  const [recording, setRecording] = useState(false);
  const [micError, setMicError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const chunks = useRef<Blob[]>([]);

  const release = () => { stream.current?.getTracks().forEach((t) => t.stop()); stream.current = null; };

  const start = useCallback(async () => {
    setMicError(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setMicError("This browser can't record audio. Type your question instead.");
      return false;
    }
    try {
      stream.current = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mime = TYPES.find((t) => MediaRecorder.isTypeSupported(t));
      recorder.current = new MediaRecorder(stream.current, mime ? { mimeType: mime } : undefined);
      chunks.current = [];
      recorder.current.ondataavailable = (e) => { if (e.data.size) chunks.current.push(e.data); };
      recorder.current.start();
      setRecording(true);
      return true;
    } catch (e) {
      release();
      setMicError(e instanceof DOMException && e.name === "NotAllowedError"
        ? "Drishti needs the microphone. Allow it in your browser, or type your question."
        : "No microphone found. Type your question instead.");
      return false;
    }
  }, []);

  const stop = useCallback((): Promise<Blob | null> => new Promise((resolve) => {
    const r = recorder.current;
    if (!r || r.state === "inactive") { setRecording(false); release(); resolve(null); return; }
    r.onstop = () => {
      const type = (r.mimeType || "audio/webm").split(";")[0];
      release();
      setRecording(false);
      const blob = new Blob(chunks.current, { type });
      resolve(blob.size > 800 ? blob : null); // under a fraction of a second is just a click
    };
    r.stop();
  }), []);

  useEffect(() => () => {
    try { if (recorder.current?.state === "recording") recorder.current.stop(); } catch { /* already stopped */ }
    release();
  }, []);

  return { recording, micError, start, stop };
}
