"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { sampleNotebookStream } from "@/lib/sampleNotebook";

export type CameraState = "idle" | "starting" | "ready" | "denied" | "unavailable";

function release(stream: MediaStream | null) {
  stream?.getTracks().forEach((track) => track.stop());
}

/**
 * Live camera preview: rear camera by default, or front camera for a phone on a stand.
 * A late permission response must never restart a camera that the child stopped.
 */
export function useCamera(
  { facing = "environment", autoStart = true }: { facing?: "environment" | "user"; autoStart?: boolean } = {},
) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const generation = useRef(0);
  const active = useRef(false);
  const overrideRef = useRef<"environment" | "user" | null>(null);
  const [state, setState] = useState<CameraState>("idle");
  const [override, setOverride] = useState<"environment" | "user" | null>(null);
  const side = override ?? facing;

  const stop = useCallback(() => {
    active.current = false;
    generation.current++;
    release(streamRef.current);
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    setState("idle");
  }, []);

  const start = useCallback(async (sample: boolean, targetSide: "environment" | "user") => {
    stop();
    active.current = true;
    const ticket = generation.current;
    setState("starting");
    let stream: MediaStream | null = null;
    const drop = (s: MediaStream | null) => {
      release(s);
      if (s && streamRef.current === s) streamRef.current = null;
    };
    try {
      if (sample) {
        stream = sampleNotebookStream();
        streamRef.current = stream;
      } else {
        if (!navigator.mediaDevices?.getUserMedia) {
          stop();
          setState("unavailable");
          return;
        }
        const size = { width: { ideal: 1920 }, height: { ideal: 1080 } };
        // "ideal" is only a preference and many phones ignore it and open the rear camera. Ask for the exact side first,
        // and fall back to the preference only when the device has no such camera (a laptop webcam, say).
        try {
          stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { exact: targetSide }, ...size }, audio: false });
        } catch (e) {
          if (ticket !== generation.current) return;
          if (e instanceof DOMException && e.name === "NotAllowedError") throw e;
          stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: targetSide }, ...size }, audio: false });
        }
        if (ticket !== generation.current) {
          release(stream);
          return;
        }
        // Register before enumerating devices so stop() or unmount releases the camera immediately.
        streamRef.current = stream;
        // Still the wrong side? Look for a camera whose label names the side we want.
        if (targetSide === "user" && stream.getVideoTracks()[0]?.getSettings().facingMode === "environment") {
          const devices = await navigator.mediaDevices.enumerateDevices();
          if (ticket !== generation.current) {
            drop(stream);
            return;
          }
          const front = devices.find((d) => d.kind === "videoinput" && /front|user|selfie|facetime/i.test(d.label));
          if (front) {
            drop(stream);
            stream = null;
            stream = await navigator.mediaDevices.getUserMedia({ video: { deviceId: { exact: front.deviceId }, ...size }, audio: false });
            if (ticket !== generation.current) {
              release(stream);
              return;
            }
            streamRef.current = stream;
          }
        }
      }
      const video = videoRef.current;
      if (ticket !== generation.current || !video) {
        drop(stream);
        if (ticket === generation.current) stop();
        return;
      }
      video.srcObject = stream;
      await video.play().catch(() => undefined);
      if (ticket !== generation.current) {
        drop(stream);
        if (video.srcObject === stream) video.srcObject = null;
        return;
      }
      setState("ready");
    } catch (e) {
      drop(stream);
      if (ticket !== generation.current) return;
      stop();
      setState(e instanceof DOMException && e.name === "NotAllowedError" ? "denied" : "unavailable");
    }
  }, [stop]);

  const retry = useCallback(() => start(false, overrideRef.current ?? facing), [facing, start]);
  const startSample = useCallback(() => start(true, overrideRef.current ?? facing), [facing, start]);

  useEffect(() => {
    if (autoStart) void start(false, overrideRef.current ?? facing);
    return stop;
  }, [autoStart, facing, start, stop]);

  const flip = useCallback(() => {
    const nextSide = (overrideRef.current ?? facing) === "user" ? "environment" : "user";
    overrideRef.current = nextSide;
    setOverride(nextSide);
    if (active.current) void start(false, nextSide);
  }, [facing, start]);

  return { videoRef, state, retry, startSample, stop, flip, side };
}
