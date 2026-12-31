"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { sampleNotebookStream } from "@/lib/sampleNotebook";

export type CameraState = "idle" | "starting" | "ready" | "denied" | "unavailable";

function release(stream: MediaStream | null) {
  stream?.getTracks().forEach((track) => track.stop());
}

/** A late permission response must never restart a camera that the child stopped. */
export function useCamera(autoStart: boolean) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const generation = useRef(0);
  const [state, setState] = useState<CameraState>("idle");

  const stop = useCallback(() => {
    generation.current++;
    release(streamRef.current);
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    setState("idle");
  }, []);

  const start = useCallback(async (sample: boolean) => {
    stop();
    const ticket = generation.current;
    setState("starting");
    try {
      const stream = sample ? sampleNotebookStream() : await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } },
        audio: false,
      });
      const video = videoRef.current;
      if (ticket !== generation.current || !video) {
        release(stream);
        return;
      }
      streamRef.current = stream;
      video.srcObject = stream;
      await video.play();
      if (ticket === generation.current) setState("ready");
    } catch (e) {
      if (ticket !== generation.current) return;
      stop();
      setState(e instanceof DOMException && e.name === "NotAllowedError" ? "denied" : "unavailable");
    }
  }, [stop]);

  const retry = useCallback(() => start(false), [start]);
  const startSample = useCallback(() => start(true), [start]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- sync camera access with the practice mode
    if (autoStart) void retry();
    return stop;
  }, [autoStart, retry, stop]);

  return { videoRef, state, retry, startSample, stop };
}
