"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useCamera } from "@/hooks/useCamera";
import {
  ApiError, askHelp as requestHelp, getAttempt, getProgress, nextQuestion, skipExplanation, uploadAttempt, type Attempt, type MistakeMark, type Progress,
} from "@/lib/api";
import { captureAttemptImage, frameDiff, meanBrightness, thumbnail } from "@/lib/notebook";
import { IDLE, isGuidance, mistakeOf, noteFor, stepViews, toCoach, type Coach, type StepView } from "@/lib/coach";

const MIN_GAP_MS = 10000; // never upload a photo more often than this, unless the child asks ("check")
const LOOK_EVERY_MS = 2500; // how often we glance at the camera
const CHANGED = 0.003; // fraction of pixels that moved a lot = "new writing"
const STILL = 0.02; // two glances this alike = the page is not moving (camera noise stays well under this)
const MAX_WAIT_MS = 6000; // never wait longer than this for a perfectly still page
const REFRESH_MS = 20000; // re-check an unchanged page this often while still unsolved
const POLL_MS = 400;
const POLL_TIMEOUT_MS = 60000;
const LONG_POLL_SEC = 18;
const MAX_DIM = 1600;
const MIN_BRIGHTNESS = 18; // reject pitch-dark frames on auto-capture before spending upload bandwidth

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/**
 * The live loop: glance at the camera, upload only when the page changed,
 * poll the grader, and turn the result into prompter state.
 */
export function useLiveCoach(
  stationId: string,
  opts: {
    practising: boolean;
    started?: boolean;
    facing?: "environment" | "user";
    stand?: boolean;
    manual?: boolean;
    hold?: boolean;
  },
) {
  const { practising, started = true, facing = "environment", stand, manual, hold: holdOpt } = opts;
  const refreshMs = stand ? Infinity : REFRESH_MS;   // on a stand the page sits there for minutes: look again only when it changes or the child says "check"
  // The guidance only changes when a new real answer arrives; looking, notes and the live reading sit beside it.
  const [coach, setCoach] = useState<Coach>(IDLE);
  const [mistake, setMistake] = useState<{ attemptId: string; mark: MistakeMark } | null>(null);
  const [looking, setLooking] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [reading, setReading] = useState<StepView[]>([]);
  const [frameUrl, setFrameUrl] = useState<string | null>(null);
  const [progress, setProgress] = useState<Progress | null>(null);
  // Wait for the server's mode before requesting a camera; start before `started` so StandSetup shows camera health.
  const cameraOn = practising && progress?.local_homework_scan === false && !progress.done;
  const camera = useCamera({ facing, autoStart: cameraOn });
  const { videoRef } = camera;
  const cameraReady = cameraOn && started && camera.state === "ready";
  const [error, setError] = useState<string | null>(null);
  const [authLost, setAuthLost] = useState(false);

  const manualRef = useRef(!!manual);
  useEffect(() => { manualRef.current = !!manual; }, [manual]);
  const attemptRef = useRef<Attempt | null>(null);
  const questionIdRef = useRef<string | null>(null);
  const lastThumb = useRef<Uint8Array | null>(null);
  const prevGlance = useRef<Uint8Array | null>(null);
  const changedAt = useRef(0); // when the page first differed from what we last sent
  const lastSentAt = useRef(0);
  const busy = useRef(false);
  // While Drishti is talking (or a result is on screen being read), the child is listening, not writing: do not look at the page.
  const hold = useRef(false);
  const rebase = useRef(false); // when the hold ends, forget how the page looked before it: only a change made AFTER it counts
  useEffect(() => { hold.current = !!holdOpt; if (holdOpt) rebase.current = true; }, [holdOpt]);
  const emptyReads = useRef(0); // consecutive looks that read nothing: the page is not readable, so stop re-sending it at every flicker
  const force = useRef(false);
  const canvas = useRef<HTMLCanvasElement | null>(null);
  const lookRef = useRef<(() => Promise<void>) | null>(null);

  const apply = useCallback((a: Attempt | null) => {
    attemptRef.current = a;
    if (!a) { // new question: start clean
      setCoach(IDLE); setNote(null); setReading([]); setLooking(false); setMistake(null);
      return;
    }
    if (a.status === "processing") { setLooking(true); return; }
    setLooking(false);
    const lines = stepViews(a);
    emptyReads.current = lines.length ? 0 : emptyReads.current + 1;
    if (lines.length) setReading(lines);
    const next = toCoach(a);
    setMistake(mistakeOf(a));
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

    const pollMark = async (attemptId: string) => {
      // Runs detached after the verdict so `busy` is already released and the child can tap Check immediately.
      // Long-polls (?wait=18&wait_mark=true) so the circle arrives as soon as marking finishes without 3s polling gaps.
      const t1 = Date.now();
      let failures = 0;
      while (live && attemptRef.current?.attempt_id === attemptId && Date.now() - t1 < 100000) {
        let a: Attempt;
        try {
          a = await getAttempt(attemptId, { wait: LONG_POLL_SEC, waitMark: true });
          failures = 0;
        } catch {
          failures++;
          if (failures > 3) break;
          await sleep(1000);
          continue;
        }
        if (mistakeOf(a)) {
          if (live && attemptRef.current?.attempt_id === attemptId) apply(a);
          break;
        }
        if (a.validation_reason_code === "no_new_work_since_last_capture" || a.latency_ms_breakdown?.mark_done) break;
        await sleep(500);
      }
    };

    const settle = async (first: Attempt) => {
      let a = first;
      apply(a);
      const t0 = Date.now();
      let failures = 0;
      while (live && a.status === "processing" && Date.now() - t0 < POLL_TIMEOUT_MS) {
        try {
          a = await getAttempt(a.attempt_id, { wait: LONG_POLL_SEC });
          failures = 0;
        } catch (err) {
          failures++;
          if (failures > 2) throw err;
          await sleep(POLL_MS);
          continue;
        }
        if (a.status === "processing") await sleep(POLL_MS);
      }
      if (live) apply(a);
      // The circle is drawn a little after the answer is ready, so wait for it in the background without blocking Check.
      // Skip carried-forward unchanged attempts (they never trigger new marking).
      if (
        live
        && a.status === "complete"
        && a.error_step_index != null
        && a.validation_reason_code !== "no_new_work_since_last_capture"
        && !mistakeOf(a)
      ) {
        void pollMark(a.attempt_id);
      }
    };

    const look = async () => {
      const video = videoRef.current;
      const cv = canvas.current;
      if (!video || !cv || busy.current || (hold.current && !force.current) || document.hidden || !questionIdRef.current) return;   // an explicit Check always goes through, even while Drishti is speaking
      if (manualRef.current && !force.current) return;   // manual mode: only look when the child taps Check or says "check"
      if (attemptRef.current?.student_state === "solved" && !force.current) return;

      const thumb = thumbnail(video, cv);
      if (!thumb) return;
      if (rebase.current) {
        rebase.current = false;
        lastThumb.current = thumb;
        prevGlance.current = thumb;
        changedAt.current = 0;
        if (!force.current) return; // an explicit Check still proceeds after rebasing
      }
      // wait until the page is still (a moving hand is not "finished writing"), but never more than MAX_WAIT_MS
      const still = !!prevGlance.current && frameDiff(thumb, prevGlance.current) <= STILL;
      prevGlance.current = thumb;
      const stale = Date.now() - lastSentAt.current > refreshMs;
      const needed = CHANGED * 2 ** Math.min(emptyReads.current, 4); // after each empty read, a bigger change is needed to try again
      const changed = !lastThumb.current || frameDiff(thumb, lastThumb.current) > needed;
      if (changed && !changedAt.current) changedAt.current = Date.now();
      if (!changed) changedAt.current = 0;
      const waited = changedAt.current > 0 && Date.now() - changedAt.current > MAX_WAIT_MS;
      if (!force.current && !stale && !(changed && (still || waited))) return;

      if (!force.current && Date.now() - lastSentAt.current < MIN_GAP_MS) return;
      // Client darkness pre-gate: skip pitch-dark auto-captures locally with zero network upload (never gate a forced Check).
      if (!force.current && meanBrightness(thumb) < MIN_BRIGHTNESS) {
        setNote("It's too dark. Add some light.");
        return;
      }
      const fresh = force.current || changed;
      busy.current = true;
      try {
        const blob = await captureAttemptImage(video, cv, MAX_DIM);
        if (!blob) return;
        force.current = false;
        changedAt.current = 0;
        lastThumb.current = thumb;
        lastSentAt.current = Date.now();
        setLooking(true);
        setFrameUrl((old) => { if (old) URL.revokeObjectURL(old); return URL.createObjectURL(blob); });
        await settle(await uploadAttempt(stationId, blob, fresh));
        setError(null);
      } catch (e) {
        if (live) { setLooking(false); fail(e); }
      } finally {
        busy.current = false;
      }
    };

    lookRef.current = look;
    const id = setInterval(() => void look(), LOOK_EVERY_MS);
    return () => {
      live = false;
      lookRef.current = null;
      clearInterval(id);
    };
  }, [cameraReady, stationId, videoRef, apply, fail, refreshMs]);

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

  /** "Help me": guided help on what is written so far (or on the question, if nothing is). Each ask is one round nearer the answer. */
  const askHelp = useCallback(async (said?: string) => {
    try {
      apply(await requestHelp(stationId, said));
    } catch (e) {
      fail(e);
    }
  }, [stationId, apply, fail]);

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
    void lookRef.current?.();
  }, []);

  return { camera, coach, mistake, looking, note, reading, frameUrl, progress, applyProgress, error, authLost, askHint, askHelp, checkNow, goNext };
}
