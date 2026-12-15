"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { sampleNotebookStream } from "@/lib/sampleNotebook";

export type CameraState = "starting" | "ready" | "denied" | "unavailable";

/** Live camera preview: the rear camera by default, or the front one for a phone on a stand (the screen then faces the student). getUserMedia needs a secure context (https or localhost). */
export function useCamera(facing: "environment" | "user" = "environment") {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [state, setState] = useState<CameraState>("starting");
  const [override, setOverride] = useState<"environment" | "user" | null>(null);
  const side = override ?? facing;

  const start = useCallback(async () => {
    setState("starting");
    if (!navigator.mediaDevices?.getUserMedia) {
      setState("unavailable");
      return;
    }
    try {
      const size = { width: { ideal: 1920 }, height: { ideal: 1080 } };
      // "ideal" is only a preference and many phones ignore it and open the rear camera. Ask for the exact side first,
      // and fall back to the preference only when the device has no such camera (a laptop webcam, say).
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { exact: side }, ...size }, audio: false });
      } catch (e) {
        if (e instanceof DOMException && e.name === "NotAllowedError") throw e;
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: side }, ...size }, audio: false });
      }
      // Still the wrong side? Look for a camera whose label names the side we want.
      if (side === "user" && stream.getVideoTracks()[0]?.getSettings().facingMode === "environment") {
        const front = (await navigator.mediaDevices.enumerateDevices()).find((d) => d.kind === "videoinput" && /front|user|selfie|facetime/i.test(d.label));
        if (front) {
          stream.getTracks().forEach((t) => t.stop());
          stream = await navigator.mediaDevices.getUserMedia({ video: { deviceId: { exact: front.deviceId }, ...size }, audio: false });
        }
      }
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
  }, [side]);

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

  const flip = useCallback(() => { streamRef.current?.getTracks().forEach((t) => t.stop()); setOverride(side === "user" ? "environment" : "user"); }, [side]);
  return { videoRef, state, retry: start, startSample, flip, side };
}
