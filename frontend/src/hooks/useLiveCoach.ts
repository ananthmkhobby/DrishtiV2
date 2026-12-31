"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useCamera } from "@/hooks/useCamera";
import {
  ApiError, getAttempt, getProgress, nextQuestion, skipExplanation, uploadAttempt, type Attempt, type Progress,
} from "@/lib/api";
import { frameDiff, thumbnail } from "@/lib/notebook";
import { IDLE, isGuidance, noteFor, stepViews, toCoach, type Coach, type StepView } from "@/lib/coach";

const LOOK_EVERY_MS = 2500; // how often we glance at the camera
const CHANGED = 0.003; // fraction of pixels that moved a lot = "new writing"
const STILL = 0.02; // two glances this alike = the page is not moving (camera noise stays well under this)
const MAX_WAIT_MS = 6000; // never wait longer than this for a perfectly still page
const REFRESH_MS = 20000; // re-check an unchanged page this often while still unsolved
const POLL_MS = 900;
const POLL_TIMEOUT_MS = 60000;
const MAX_W = 1280;

function jpeg(video: HTMLVideoElement, canvas: HTMLCanvasElement): Promise<Blob | null> {
  const scale = Math.min(1, MAX_W / video.videoWidth);
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext("2d")?.drawImage(video, 0, 0, canvas.width, canvas.height);
  return new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.72));
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/**
 * The live loop: glance at the camera, upload only when the page changed,
 * poll the grader, and turn the result into prompter state.
 */
export function useLiveCoach(stationId: string, practising: boolean) {
  // The guidance only changes when a new real answer arrives; looking, notes and the live reading sit beside it.
  const [coach, setCoach] = useState<Coach>(IDLE);
  const [looking, setLooking] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [reading, setReading] = useState<StepView[]>([]);
  const [frameUrl, setFrameUrl] = useState<string | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  // Wait for the server's mode before requesting a camera or scheduling any uploads.
  const automatic = practising && progress?.local_homework_scan === false && !progress.done;
  const camera = useCamera(automatic);
  const { videoRef } = camera;
  const cameraReady = automatic && camera.state === "ready";
  const [error, setError] = useState<string | null>(null);
  const [authLost, setAuthLost] = useState(false);

  const attemptRef = useRef<Attempt | null>(null);
  const questionIdRef = useRef<string | null>(null);
  const lastThumb = useRef<Uint8Array | null>(null);
  const prevGlance = useRef<Uint8Array | null>(null);
  const changedAt = useRef(0); // when the page first differed from what we last sent
  const lastSentAt = useRef(0);
  const busy = useRef(false);
  const force = useRef(false);
  const canvas = useRef<HTMLCanvasElement | null>(null);

  const apply = useCallback((a: Attempt | null) => {
    attemptRef.current = a;
    if (!a) { // new question: start clean
      setCoach(IDLE); setNote(null); setReading([]); setLooking(false);
      return;
    }
    if (a.status === "processing") { setLooking(true); return; }
    setLooking(false);
    const lines = stepViews(a);
    if (lines.length) setReading(lines);
    const next = toCoach(a);
    if (isGuidance(next)) {
      setNote(null);
      // a hint the child already got stays on screen while they work, until the answer really changes
      setCoach((prev) => (next.tone === "check" && !next.hint && prev.tone === "check" && prev.hint ? { ...next, hint: prev.hint } : next));
    } else {
      setNote(noteFor(a)); // blurry, dark, can't read: tell them, but keep the guidance
    }
  }, []);

  const fail = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) setAuthLost(true);
    else setError(e instanceof ApiError ? e.message : "Can't reach the server. I'll keep trying.");
  }, []);

  // A poll started before a submission or question change cannot overwrite its result.
  const progressRevision = useRef(0);
  const applyProgress = useCallback((p: Progress) => {
    progressRevision.current++;
    setProgress(p);
    if (p.question_id !== questionIdRef.current) {
      questionIdRef.current = p.question_id;
      lastThumb.current = null;
      prevGlance.current = null;
      apply(null);
    }
  }, [apply]);

  // Which question is the child on? Reset the coach when it changes.
  useEffect(() => {
    let live = true;
    const tick = async () => {
      try {
        const revision = progressRevision.current;
        const p = await getProgress(stationId);
        if (!live || revision !== progressRevision.current) return;
        setError(null);
        applyProgress(p);
      } catch (e) {
        if (live) fail(e);
      }
    };
    void tick();
    const id = setInterval(tick, 6000);
    return () => {
      live = false;
      clearInterval(id);
    };
  }, [stationId, applyProgress, fail]);

  // Look -> upload -> poll.
  useEffect(() => {
    if (!cameraReady) return;
    let live = true;
    canvas.current ??= document.createElement("canvas");

    const settle = async (first: Attempt) => {
      let a = first;
      apply(a);
      const t0 = Date.now();
      while (live && a.status === "processing" && Date.now() - t0 < POLL_TIMEOUT_MS) {
        await sleep(POLL_MS);
        a = await getAttempt(a.attempt_id);
      }
      if (live) apply(a);
    };

    const look = async () => {
      const video = videoRef.current;
      const cv = canvas.current;
      if (!video || !cv || busy.current || document.hidden || !questionIdRef.current) return;
      if (attemptRef.current?.student_state === "solved" && !force.current) return;

      const thumb = thumbnail(video, cv);
      if (!thumb) return;
      // wait until the page is still (a moving hand is not "finished writing"), but never more than MAX_WAIT_MS
      const still = !!prevGlance.current && frameDiff(thumb, prevGlance.current) <= STILL;
      prevGlance.current = thumb;
      const stale = Date.now() - lastSentAt.current > REFRESH_MS;
      const changed = !lastThumb.current || frameDiff(thumb, lastThumb.current) > CHANGED;
      if (changed && !changedAt.current) changedAt.current = Date.now();
      if (!changed) changedAt.current = 0;
      const waited = changedAt.current > 0 && Date.now() - changedAt.current > MAX_WAIT_MS;
      if (!force.current && !stale && !(changed && (still || waited))) return;

      busy.current = true;
      try {
        const blob = await jpeg(video, cv);
        if (!blob) return;
        force.current = false;
        changedAt.current = 0;
        lastThumb.current = thumb;
        lastSentAt.current = Date.now();
        setLooking(true);
        setFrameUrl((old) => { if (old) URL.revokeObjectURL(old); return URL.createObjectURL(blob); });
        await settle(await uploadAttempt(stationId, blob));
        setError(null);
      } catch (e) {
        if (live) { setLooking(false); fail(e); }
      } finally {
        busy.current = false;
      }
    };

    const id = setInterval(() => void look(), LOOK_EVERY_MS);
    return () => {
      live = false;
      clearInterval(id);
    };
  }, [cameraReady, stationId, videoRef, apply, fail]);

  /** Student is done thinking about the counter-question and wants the hint. */
  const askHint = useCallback(async () => {
    const a = attemptRef.current;
    if (!a) return;
    try {
      apply(await skipExplanation(a.attempt_id));
    } catch (e) {
      fail(e);
    }
  }, [apply, fail]);

  /** Move to the next unsolved question (after solving one, or to skip a hard one). */
  const goNext = useCallback(async () => {
    try {
      applyProgress(await nextQuestion(stationId));
    } catch (e) {
      fail(e);
    }
  }, [stationId, applyProgress, fail]);

  /** Look again right now, even if the page hasn't changed. */
  const checkNow = useCallback(() => {
    force.current = true;
  }, []);

  return { camera, coach, looking, note, reading, frameUrl, progress, applyProgress, error, authLost, askHint, checkNow, goNext };
}
