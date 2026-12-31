"use client";
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { abandonJob, acceptJob, ApiError, declineJob, getJobs, offerJob, reachStage, startQuest, type Job, type JobsState, type JobStage } from "@/lib/api";
import type { Neighbourhood3D } from "@/lib/neighbourhood3d";
import { guide, planRoute, type Guidance, type Pt, type Town, type TownPlace } from "@/lib/route";

const REACH_RADIUS = 3.3;
const FIRST_OFFER_MS = [25_000, 15_000] as const; // a new order arrives after this much quiet: 25 to 40 seconds
const AFTER_DECLINE_MS = 60_000;

export interface Focus { job: Job; stage: JobStage; label: string; point: Pt; place: TownPlace | null; n: number }

/**
 * Everything about delivery jobs on the street: the notification that arrives when the child is idle, the stage they are heading for
 * (with a beacon over it, arrows painted along the way and directions in words), and opening the right question when they get there.
 * The server decides what happens next; this only reports "I have reached it" and shows what comes back.
 */
export function useJobs({ childId, enabled, paused, engine, engineKey, town, laneName, resumeOnReach }: {
  childId: string; enabled: boolean; paused: boolean; engine: RefObject<Neighbourhood3D | null>; engineKey: string; town: Town | null; laneName: (x: number) => string;
  resumeOnReach?: () => void;
}) {
  const [jobs, setJobs] = useState<JobsState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dismissed, setDismissed] = useState<string | null>(null); // a question the child closed: "jobId:stage"
  const [summary, setSummary] = useState<{ tip: number; title: string; emoji: string } | null>(null);
  const [guidance, setGuidance] = useState<Guidance | null>(null);
  const [bearing, setBearing] = useState<number | null>(null);
  const [distance, setDistance] = useState(0); // steps to where the child is heading, as the crow flies: for the sound cue
  const nextOfferAt = useRef(0);
  const routeKey = useRef("");
  const reaching = useRef(false);
  const last = useRef<{ active: Job | null; tips: number }>({ active: null, tips: 0 });

  const fail = useCallback((e: unknown) => setError(e instanceof ApiError ? e.message : "Can't reach the street. Try again in a moment."), []);

  /** Take a new state from the server, and notice a job that has just been delivered. */
  const apply = useCallback((s: JobsState) => {
    const prev = last.current;
    if (prev.active && !s.active && s.today.tips >= prev.tips && s.today.delivered > 0) setSummary({ tip: s.today.tips - prev.tips, title: prev.active.title, emoji: prev.active.emoji });
    last.current = { active: s.active, tips: s.today.tips };
    setJobs(s);
  }, []);

  const refresh = useCallback(() => getJobs(childId).then(apply).catch(() => {}), [childId, apply]);
  useEffect(() => { if (enabled) void refresh(); }, [enabled, refresh]);

  const offer = jobs?.offer ?? null;
  const active = jobs?.active ?? null;

  // a new order arrives after a quiet spell, like a notification: never while one is open, and always a fresh wait after the last one
  useEffect(() => {
    if (offer || active) { nextOfferAt.current = 0; return; } // (declining or giving up sets its own, longer wait just after this)
    if (!enabled || paused || summary || !jobs?.can_offer) return;
    if (!nextOfferAt.current) nextOfferAt.current = Date.now() + FIRST_OFFER_MS[0] + Math.random() * FIRST_OFFER_MS[1];
    const t = setTimeout(() => { offerJob(childId).then(apply).catch(() => {}); }, Math.max(1000, nextOfferAt.current - Date.now()));
    return () => clearTimeout(t);
  }, [enabled, paused, summary, offer, active, jobs?.can_offer, childId, apply]);

  const requestOffer = useCallback(async () => {
    setBusy(true); setError("");
    try { apply(await offerJob(childId)); } catch (e) { fail(e); } finally { setBusy(false); }
  }, [childId, apply, fail]);
  const beginQuest = useCallback(async () => {
    setBusy(true); setError("");
    try { apply(await startQuest(childId)); } catch (e) { fail(e); void refresh(); } finally { setBusy(false); }
  }, [childId, apply, fail, refresh]);
  const accept = useCallback(async () => {
    if (!offer) return;
    setBusy(true); setError("");
    try { apply(await acceptJob(childId, offer.id)); } catch (e) { fail(e); void refresh(); } finally { setBusy(false); }
  }, [offer, childId, apply, fail, refresh]);
  const decline = useCallback(async () => {
    if (!offer) return;
    nextOfferAt.current = Date.now() + AFTER_DECLINE_MS;
    try { apply(await declineJob(childId, offer.id)); } catch (e) { fail(e); }
  }, [offer, childId, apply, fail]);
  const abandon = useCallback(async () => {
    if (!active) return;
    nextOfferAt.current = Date.now() + AFTER_DECLINE_MS;
    try { apply(await abandonJob(childId, active.id)); } catch (e) { fail(e); }
  }, [active, childId, apply, fail]);

  // where the child is heading now: the stage the job is on
  const stage = active && active.current !== null ? active.stages[active.current] : null;
  const focus: Focus | null = (() => {
    if (!active || !stage) return null;
    const visits = active.stages.filter((s) => s.place);
    const dropoff = visits[visits.length - 1]?.place ?? null;
    const place = stage.place ? (town?.places.find((p) => p.id === stage.place!.id) ?? null) : null;
    const point = stage.place ? { x: stage.place.x, z: stage.place.z } : { x: stage.at!.x, z: stage.at!.z };
    const label = stage.label
      ?? (stage.place
        ? stage.role === "pickup" ? `Collect the order at ${stage.place.name}` : `Deliver to ${stage.place.name}`
        : `Head for ${stage.at!.name}${dropoff ? `, on the way to ${dropoff.name}` : ""}`);
    return { job: active, stage, label, point, place, n: stage.i + 1 };
  })();
  const focusKey = focus ? `${focus.job.id}:${focus.stage.i}` : "";

  // the question or the moment for the stage the child has reached
  const modal: "visit" | "event" | null = active && focus && focus.stage.reached && focusKey !== dismissed ? (active.challenge ? "visit" : active.situation ? "event" : null) : null;

  const onReach = useRef<(id: string) => void>(() => {});
  useEffect(() => {
    onReach.current = (id: string) => {
      if (!focus || id !== focusKey || reaching.current) return;
      reaching.current = true;
      reachStage(childId, focus.job.id, focus.stage.i).then((s) => { apply(s); setDismissed(null); resumeOnReach?.(); }).catch(fail).finally(() => { reaching.current = false; });
    };
  });

  // mark the stage on the street: a spot to reach, a beacon over it, and the way there painted on the ground
  useEffect(() => {
    const e = engine.current;
    if (!e) return;
    if (!focus || focus.stage.reached) { e.setTargets([]); e.setBeacon(null); e.setRoute(null); e.setGuide(null); return; }
    e.setTargets([{ id: focusKey, x: focus.point.x, z: focus.point.z, r: REACH_RADIUS }]);
    e.setBeacon(focus.point);
    e.setGuide(focus.point);
    routeKey.current = "";
  }, [focusKey, focus?.stage.reached, engine, engineKey]); // eslint-disable-line react-hooks/exhaustive-deps -- focus itself changes every render; its key says when it really changed

  // directions in words, refreshed as the child walks
  useEffect(() => {
    const e = engine.current;
    if (!e || !town || !focus || focus.stage.reached) return; // (what is shown is derived below, so nothing needs clearing here)
    const look = () => {
      const pos = e.position();
      setDistance(Math.round(Math.hypot(focus.point.x - pos.x, focus.point.z - pos.z)));
      const route = planRoute(pos, focus.point, town);
      const key = `${route.map((p) => `${Math.round(p.x)},${Math.round(p.z)}`).join(">")}|${Math.round(pos.x / 3)},${Math.round(pos.z / 3)}`;
      if (key !== routeKey.current) { routeKey.current = key; e.setRoute([pos, ...route]); }
      setGuidance(guide(pos, route, town, focus.place, laneName));
    };
    look();
    const t = setInterval(look, 600);
    return () => clearInterval(t);
  }, [focusKey, focus?.stage.reached, town, engine, engineKey, laneName]); // eslint-disable-line react-hooks/exhaustive-deps -- as above

  /** The child is back from a question or moment: ask the server what comes next. */
  const stageDone = useCallback(async () => { setDismissed(null); await refresh(); }, [refresh]);

  return {
    jobs, offer, active, focus, modal, guidance: focus && !focus.stage.reached ? guidance : null, bearing: focus && !focus.stage.reached ? bearing : null, distance, setBearing, busy, error, summary, onReach,
    requestOffer, beginQuest, accept, decline, abandon, stageDone, apply, refresh,
    closeModal: () => setDismissed(focusKey), reopen: () => setDismissed(null), dismissed: !!focus && focusKey === dismissed,
    clearSummary: () => setSummary(null), clearError: () => setError(""),
    walkThere: () => { if (focus) engine.current?.goTo(focus.point); },
  };
}
