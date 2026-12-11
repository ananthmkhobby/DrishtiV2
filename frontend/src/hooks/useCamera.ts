"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { sampleNotebookStream } from "@/lib/sampleNotebook";

export type CameraState = "starting" | "ready" | "denied" | "unavailable";

/** Rear camera live preview. getUserMedia needs a secure context (https or localhost). */
export function useCamera() {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [state, setState] = useState<CameraState>("starting");

  const start = useCallback(async () => {
    setState("starting");
    if (!navigator.mediaDevices?.getUserMedia) {
      setState("unavailable");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } },
        audio: false,
      });
      streamRef.current = stream;
      const v = videoRef.current;
      if (v) {
        v.srcObject = stream;
        await v.play().catch(() => undefined);
      }
      setState("ready");
    } catch (e) {
      setState(e instanceof DOMException && e.name === "NotAllowedError" ? "denied" : "unavailable");
    }
  }, []);

  /** Demo: no webcam needed. Shows a canvas notebook that fills in as if a child were writing. */
  const startSample = useCallback(async () => {
    const stream = sampleNotebookStream();
    streamRef.current = stream;
    const v = videoRef.current;
    if (v) {
      v.srcObject = stream;
      await v.play().catch(() => undefined);
    }
    setState("ready");
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- starting the camera is the effect's job
    void start();
    return () => streamRef.current?.getTracks().forEach((t) => t.stop());
  }, [start]);

  return { videoRef, state, retry: start, startSample };
}
