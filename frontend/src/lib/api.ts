import type { Town } from "./route";
/**
 * Drishti API client. Three kinds of token, each in its own localStorage key:
 *   device  - this tablet is linked to a family (lists children, starts homework)
 *   station - one child working one homework (camera + prompter)
 *   guardian - the parent or guardian login (children, homework, concepts, progress)
 * Base URL: NEXT_PUBLIC_API_URL, else the Next.js proxy at /api/backend.
 */

const BASE = process.env.NEXT_PUBLIC_API_URL ?? "/api/backend";

export type TokenKind = "device" | "station" | "guardian";
const KEY = (k: TokenKind) => `drishti.${k}`;

export function getToken(kind: TokenKind): string | null {
  try {
    return localStorage.getItem(KEY(kind));
  } catch {
    return null;
  }
}

export function setToken(kind: TokenKind, token: string | null): void {
  try {
    if (token) localStorage.setItem(KEY(kind), token);
    else localStorage.removeItem(KEY(kind));
  } catch {
    /* storage disabled: stays signed in for this page only */
  }
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) {
    super(message);
  }
}

async function request<T>(kind: TokenKind | null, path: string, init: RequestInit = {}): Promise<T> {
  const token = kind ? getToken(kind) : null;
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData) && !(init.body instanceof Blob)) headers.set("Content-Type", "application/json");

  const res = await fetch(`${BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    if (res.status === 401 && kind) setToken(kind, null);
    throw new ApiError(res.status, body.error ?? "UNKNOWN", body.message ?? res.statusText);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

const json = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

// ── Types ────────────────────────────────────────────────────────────────────

export interface Child {
  id: string;
  name: string;
  grade: string | null;
  avatar: string;
  has_pin: boolean;
  age?: number | null;
  school?: string | null;
  reward_minutes: number | null;
  reward_label: string | null;
  answer_after_tries: number | null;
  interests?: string[];
  city?: string | null;
  area?: string | null;
  school_code?: string | null;
  multiplayer_ok?: boolean;
}

/** The interests a parent can pick from (the server accepts only these). */
export const INTERESTS: Record<string, string> = {
  cricket: "Cricket", football: "Football", drawing: "Drawing and painting", crafts: "Making and crafts", music: "Music", dance: "Dance",
  space: "Space and stars", animals: "Animals", nature: "Plants and nature", cooking: "Cooking and food", stories: "Stories and books",
  vehicles: "Cars, trains and buses", robots: "Robots and machines", puzzles: "Puzzles and thinking games", coding: "Computers and coding",
};
export const MAX_INTERESTS = 5;

export interface Reward {
  minutes: number;
  label: string;
  left: number;
  earned: boolean;
  ends_at: string | null; // set once today's reward is taken (server clock)
}

/** "homework" = questions a guardian gave; "concept" = a short lesson, then practice. */
export type TaskKind = "homework" | "concept";

export interface KidHomework {
  homework_id: string;
  title: string | null;
  subject: string | null;
  kind: TaskKind;
  due_on: string | null;
  total: number;
  solved: number;
  status: "new" | "in_progress" | "done";
}

/** Where the mistake is on the graded photo: the box is 0..1000 of the photo as it was graded (upright, straightened, cropped). */
export interface MistakeMark {
  box: [number, number, number, number];
  kind: "exact" | "line";
  token?: string;
}

export interface Step {
  text?: string;
  mark?: MistakeMark;
  [k: string]: unknown;
}

export interface Attempt {
  attempt_id: string;
  question_id: string;
  status: "processing" | "complete" | "failed" | string;
  capture_quality_status: string | null;
  capture_quality_reason: string | null;
  error_message?: string | null;
  recognized_steps: Step[] | null;
  error_step_index: number | null;
  student_state: string | null;
  validation_reason_code?: string | null;
  hint_level?: number | null;
  counter_question: string | null;
  explanation_outcome: string | null;
  hint_text: string | null;
  latency_ms_breakdown?: { mark_done?: boolean; [k: string]: unknown } | null;
}

export interface Progress {
  local_homework_scan: boolean;
  local_homework_grading: boolean;
  can_grade_locally: boolean;
  question_done: boolean;
  homework_title: string | null;
  kind: TaskKind;
  lesson: string | null;
  total: number;
  solved: number;
  position: number;
  question_id: string | null;
  question_text: string | null;
  done: boolean;
  can_reveal: boolean;
}

export interface GuardianHomework {
  homework_id: string;
  title: string | null;
  subject: string | null;
  kind: TaskKind;
  due_on: string | null;
  total: number;
  children: { child_id: string; name: string; solved: number; status: string }[];
}

export interface ChildProgress {
  child: Child;
  independence?: Independence;
  homework: {
    homework_id: string;
    title: string | null;
    kind: TaskKind;
    total: number;
    solved: number;
    status: string;
    questions: { question_id: string; text: string; solved: boolean; attempts: number; last_state: string | null; struggled_with: string[] }[];
  }[];
}

// ── Kid (device token -> station token) ──────────────────────────────────────

export const linkTablet = (code: string, label?: string) =>
  request<{ access_token: string }>(null, "/auth/link", json({ code, ...(label ? { label } : {}) }));

export const listChildren = (kind: "device" | "guardian" = "device") => request<Child[]>(kind, "/children");

export const kidHomework = (childId: string) =>
  request<{ homework: KidHomework[]; reward: Reward | null }>("device", `/kid/children/${childId}/homework`);

export const claimReward = (childId: string) =>
  request<Reward>("device", `/kid/children/${childId}/reward/claim`, { method: "POST" });

export const startHomework = (childId: string, homeworkId: string, pin?: string) =>
  request<{ access_token: string; station_id: string; session_id: string; done: boolean }>(
    "device",
    `/kid/children/${childId}/homework/${homeworkId}/start`,
    json({ pin: pin || null }),
  );

// ── Kid (station token) ──────────────────────────────────────────────────────

export const getProgress = (stationId: string) => request<Progress>("station", `/practice-stations/${stationId}/progress`);
export const scanHomework = (stationId: string, photo: Blob, signal: AbortSignal) =>
  request<PageScan>("station", `/practice-stations/${stationId}/scan`, { method: "POST", body: photo, signal });
export interface LocalGrade { correct: boolean; message: string; progress: Progress }
export const gradeHomework = (
  stationId: string, questionId: string, answer: string, submissionId: string,
  options?: { automatic?: boolean; signal?: AbortSignal },
) => request<LocalGrade>("station", `/practice-stations/${stationId}/grade`, {
  ...json({ question_id: questionId, answer, submission_id: submissionId, automatic: options?.automatic }),
  signal: options?.signal,
});
export const nextQuestion = (stationId: string) =>
  request<Progress>("station", `/practice-stations/${stationId}/next`, { method: "POST" });

/** `fresh`: the page changed or the child asked to check, so this is a new reply, even if the words match the last one ("I don't know" again). */
export function uploadAttempt(stationId: string, image: Blob, fresh = false): Promise<Attempt> {
  const form = new FormData();
  const filename = image.type === "image/webp" ? "page.webp" : "page.jpg";
  form.append("image", image, filename);
  form.append("fresh", fresh ? "1" : "0");
  return request<Attempt>("station", `/practice-stations/${stationId}/attempts`, { method: "POST", body: form });
}

export function getAttempt(id: string, opts?: { wait?: number; waitMark?: boolean }): Promise<Attempt> {
  const qs = new URLSearchParams();
  if (opts?.wait && opts.wait > 0) qs.set("wait", String(Math.min(20, Math.round(opts.wait))));
  if (opts?.waitMark) qs.set("wait_mark", "true");
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return request<Attempt>("station", `/practice-attempts/${id}${suffix}`);
}

/** The photo as it was graded, as a blob URL (caller revokes it). The marks on a step are positions on THIS picture. */
export async function attemptPhotoUrl(id: string): Promise<string> {
  const token = getToken("station");
  const res = await fetch(`${BASE}/practice-attempts/${id}/photo`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!res.ok) throw new ApiError(res.status, "PHOTO", "No photo");
  return URL.createObjectURL(await res.blob());
}
export const skipExplanation = (id: string) =>
  request<Attempt>("station", `/practice-attempts/${id}/skip-explanation`, { method: "POST" });

// ── Guardian ─────────────────────────────────────────────────────────────────

export const whatsappLogin = (phone: string, code: string) =>
  request<{ access_token: string }>(null, "/auth/whatsapp-login", json({ phone, code }));
export const guardianLogin = (email: string, password: string) =>
  request<{ access_token: string }>(null, "/auth/login", json({ email, password }));

export const addChild = (body: { name: string; grade?: string; avatar?: string; pin?: string }) =>
  request<Child>("guardian", "/children", json(body));

export const addConcept = (body: { topic: string; subject: string; child_id?: string; count?: number }) =>
  request<{ homework_id: string; title: string; subject: string; kind: TaskKind; lesson: string; questions: number }>("guardian", "/concepts", json(body));

export const guardianHomework = () => request<{ homework: GuardianHomework[] }>("guardian", "/homework");
export const childProgress = (childId: string) => request<ChildProgress>("guardian", `/children/${childId}/progress`);
/** Something a guardian can ask and try at home for one named mistake. */
export interface CoachCard {
  code: string;
  title: string;
  what: string;
  ask: string;
  try_at_home: string;
  times?: number;
}

export interface Tonight {
  child: Child;
  level: "ok" | "nudge" | "help";
  message: string;
  coach: CoachCard | null;
}

export interface Paths {
  alone: number;
  self_fixed: number;
  after_hint: number;
  answer_shown: number;
  total: number;
  independent_pct: number | null;
}
export interface Independence {
  this_week: Paths;
  last_week: Paths;
  coach: CoachCard[];
  help_rounds: number;
  enough_evidence: boolean;
  min_evidence: number;
  summary: string;
  trend: { week_start: string; total: number; independent_pct: number | null; help_per_question: number | null }[];
  revision: { when: string; subject: string | null; question: string }[];
}
export interface TopicRecord {
  subject: string; topic: string; band: "new" | "needs practice" | "building" | "secure"; finished: number; alone: number; after_help: number;
  needed_revision: number; streak: number; first_month: string | null; last_seen: string | null; days_since: number | null; review_due: boolean;
}
export interface LearningRecord {
  child: string; topics: TopicRecord[]; months: { month: string; finished: number; alone: number; answer_shown: number }[];
  totals: { topics: number; finished: number; secure: number; needs_practice: number; review_due: number };
}
export const learningRecord = (childId: string) => request<LearningRecord>("guardian", `/children/${childId}/learning-record`);
export const independence = (childId: string) => request<Independence>("guardian", `/children/${childId}/independence`);
export const tonight = () => request<{ children: Tonight[] }>("guardian", "/family/tonight");
export interface LinkedDevice { id: string; label: string; description: string | null; created_at: string; last_seen_at: string | null }
export const listDevices = () => request<LinkedDevice[]>("guardian", "/family/devices");
export const renameDevice = (id: string, label: string) => request<LinkedDevice>("guardian", `/family/devices/${id}`, { method: "PATCH", body: JSON.stringify({ label }) });
export const removeDevice = (id: string) => request<void>("guardian", `/family/devices/${id}`, { method: "DELETE" });
export const signOutAllDevices = () => request<void>("guardian", "/family/devices/sign-out-all", { method: "POST" });
export const familyLinkCode = () => request<{ code: string; expires_at: string }>("guardian", "/family/link-code", { method: "POST" });

// ── Current station (the homework a child just started) ──────────────────────

export function setStation(token: string | null, stationId: string | null): void {
  setToken("station", token);
  try {
    if (stationId) localStorage.setItem("drishti.station_id", stationId);
    else localStorage.removeItem("drishti.station_id");
  } catch {
    /* ignore */
  }
}

export function getStationId(): string | null {
  try {
    return localStorage.getItem("drishti.station_id");
  } catch {
    return null;
  }
}

/** The JEE pilot set (ten questions each of Maths, Physics, Chemistry) added as homework for one child. */
export const addJeePilot = (childId: string, subjects: string[]) =>
  request<{ added: { homework_id: string; title: string; questions: number }[] }>("guardian", "/homework/jee-pilot", json({ child_id: childId, subjects }));

export function importHomework(form: FormData) {
  return request<{ homework_id: string; title: string; subject: string; due_on: string | null; questions: number; found: string[] }>("guardian", "/homework/import", {
    method: "POST",
    body: form,
  });
}

/** Read a worksheet photo without adding it, so the parent can check the words first. */
export function readHomeworkPhoto(file: File) {
  const f = new FormData();
  f.set("file", file);
  return request<{ text: string; scan: PageScan }>("guardian", "/homework/read", { method: "POST", body: f });
}

/** "Help me", or the child's spoken reply to the last question (`said`): the tutor answers what they said. */
export const askHelp = (stationId: string, said?: string) =>
  request<Attempt>("station", `/practice-stations/${stationId}/help`, json({ said: said ?? null }));
export const explainAnswer = (stationId: string, previous: string[]) =>
  request<{ text: string; level: number }>("station", `/practice-stations/${stationId}/explain`, json({ previous }));
export const revealAnswer = (stationId: string) =>
  request<{ answer: string; steps: string[]; verified?: boolean; note?: string }>("station", `/practice-stations/${stationId}/reveal`, { method: "POST" });

// ── Connect: show the question on a bigger screen (a TV or laptop browser) ────
export interface DisplayStatus { claimed: boolean; connected: boolean; receiver_age_s: number | null }
export const displayStatus = (stationId: string) => request<DisplayStatus>("station", `/practice-stations/${stationId}/display`);
export type NearbyScreen = { id: string; label: string; expires_in: number };
/** Pass the 6-digit code shown on the screen, or the id of a screen picked from the "near you" list. */
export const displayClaim = (stationId: string, how: { code: string } | { receiver_id: string }) =>
  request<{ connected: boolean }>("station", `/practice-stations/${stationId}/display/claim`, json(how));
export const displayNearby = (stationId: string) =>
  request<{ screens: NearbyScreen[]; elsewhere?: boolean }>("station", `/practice-stations/${stationId}/display/nearby`);
export const displayPublish = (stationId: string, type: string, payload: Record<string, unknown>) =>
  request<{ seq: number }>("station", `/practice-stations/${stationId}/display/events`, json({ type, payload }));
export const displayPing = (stationId: string) => request<{ ok: boolean }>("station", `/practice-stations/${stationId}/display/ping`, { method: "POST" });
/** `token` is for leaving the page: "Stop for now" clears the saved station token before this runs, so the caller passes the one it kept. */
export const displayDisconnect = (stationId: string, token?: string | null) =>
  request<{ connected: boolean }>(token ? null : "station", `/practice-stations/${stationId}/display/disconnect`,
    { method: "POST", keepalive: true, headers: token ? { Authorization: `Bearer ${token}` } : undefined });

export const updateChild = (id: string, body: { reward_minutes?: number; reward_label?: string; answer_after_tries?: number; interests?: string[]; city?: string; area?: string; school_code?: string; multiplayer_ok?: boolean }) =>
  request<Child>("guardian", `/children/${id}`, { method: "PATCH", body: JSON.stringify(body) });

// ── Onboarding: register (QR) -> Wi-Fi -> code -> WhatsApp ───────────────────

export interface RegisterBody {
  name: string; place: string; phone: string; accepted_terms: boolean; accepted_privacy: boolean;
  children: { name: string; age: number; grade: string; school: string }[];
}
export interface Registered { code: string; expires_at: string; whatsapp_number: string; whatsapp_link: string }
export const registerFamily = (body: RegisterBody) => request<Registered>(null, "/register", json(body));

export interface DeviceStatus { verified: boolean; whatsapp_number: string; whatsapp_link: string }
export const deviceStatus = () => request<DeviceStatus>("device", "/auth/device-status");

export interface WifiNetwork { ssid: string; signal: number; secured: boolean }
export const wifiStatus = () => request<{ supported: boolean; online: boolean }>(null, "/wifi/status");
export const wifiNetworks = () => request<{ supported: boolean; networks: WifiNetwork[] }>(null, "/wifi/networks");
export const wifiConnect = (ssid: string, password: string) =>
  request<{ connected: boolean; online: boolean }>(null, "/wifi/connect", json({ ssid, password }));

// ── Buddy (kid side, device token) ───────────────────────────────────────────

export type BuddyMode = "chat" | "learn" | "curiosity";
export interface BuddyMsg { role: "user" | "assistant"; content: string }
export interface BuddyReply { reply: string; mood: "happy" | "excited" | "thinking" | "curious" | "proud" | "gentle"; suggestions: string[] }

export const unlockChild = (childId: string, pin: string) =>
  request<{ ok: boolean; had_pin: boolean }>("device", `/kid/children/${childId}/unlock`, json({ pin }));
export const setChildPin = (childId: string, pin: string) =>
  request<{ ok: boolean }>("device", `/kid/children/${childId}/pin`, json({ pin }));
/** One line of a photographed page as read: by the offline reader ("offline") or by AI after the offline read looked doubtful. */
export interface ScanLine { text: string; conf: number; source: "offline" | "ai"; reasons: string[]; offline_text: string | null; unclear: boolean }
export interface PageScan { engine: string; rotation: number; ai_calls: number; page_fallback: boolean; lines: ScanLine[] }
export const buddyChat = (childId: string, mode: BuddyMode, messages: BuddyMsg[], material = "", greeted = false) =>
  request<BuddyReply>("device", `/kid/children/${childId}/buddy/chat`, json({ mode, messages, material, greeted }));
/** The buddy's words as MP3 in its warm voice (cached by the server). Rejects on any failure so the caller can fall back. */
export async function buddySpeak(childId: string, text: string, mood: string, signal?: AbortSignal): Promise<Blob> {
  const token = getToken("device");
  const res = await fetch(`${BASE}/kid/children/${childId}/buddy/speak`, {
    method: "POST", signal,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify({ text, mood }),
  });
  if (!res.ok) throw new ApiError(res.status, "SPEECH_FAILED", res.statusText);
  return res.blob();
}
// ── History: past homework and concepts, for revision ───────────────────────
export interface HistoryItem {
  homework_id: string; title: string | null; subject: string | null; kind: string; last_worked: string;
  total: number; solved: number; status: string; revisit: number; summary: string;
}
export interface HistoryQuestion {
  question_id: string; text: string; topic: string | null;
  state: "solved" | "answer_shown" | "working" | "not_started";
  how: "alone" | "self_fixed" | "after_hint" | "answer_shown" | null;
  tries: number; my_steps: string[]; answer: string | null;
  review: { mistake: string | null; full_answer: string[] | null; tip: string | null } | null;
  struggled_with: string[];
}
export interface HistoryDetail {
  homework_id: string; title: string | null; subject: string | null; kind: string; lesson: string | null;
  total: number; solved: number; summary: string; questions: HistoryQuestion[];
}
export const kidHistory = (childId: string) =>
  request<{ total: number; items: HistoryItem[] }>("device", `/kid/children/${childId}/history?limit=100`);
export const kidHistoryDetail = (childId: string, homeworkId: string) =>
  request<HistoryDetail>("device", `/kid/children/${childId}/history/${homeworkId}`);

/** What the child said, as text (Whisper on the device or in the cloud). The text still goes through buddyChat. */
export function buddyListen(childId: string, audio: Blob, signal?: AbortSignal) {
  const f = new FormData();
  f.append("audio", audio, "speech");
  return request<{ text: string; engine: string | null }>("device", `/kid/children/${childId}/buddy/listen`, { method: "POST", body: f, signal });
}
export function buddyMaterial(childId: string, file: File) {
  const f = new FormData();
  f.append("file", file);
  return request<{ text: string; scan?: PageScan | null }>("device", `/kid/children/${childId}/buddy/material`, { method: "POST", body: f });
}


// ── Textbooks: soft copies the parent uploads; the child reads them on the tablet ──
export interface Textbook {
  id: string; title: string; subject: string; grade: string; publisher: string | null;
  child_id: string | null; child_name: string | null; pages: number; size_mb: number; searchable: boolean; added: string | null;
}
export const listTextbooks = (kind: "guardian" | "device", childId?: string) =>
  request<{ books: Textbook[] }>(kind, `/textbooks${childId ? `?child_id=${childId}` : ""}`).then((r) => r.books);
export function uploadTextbook(fields: { title: string; subject: string; grade: string; childId: string; publisher: string; file: File }) {
  const f = new FormData();
  f.set("title", fields.title); f.set("subject", fields.subject); f.set("grade", fields.grade);
  if (fields.childId) f.set("child_id", fields.childId);
  if (fields.publisher) f.set("publisher", fields.publisher);
  f.set("file", fields.file);
  return request<Textbook>("guardian", "/textbooks", { method: "POST", body: f });
}
export const deleteTextbook = (id: string) => request<void>("guardian", `/textbooks/${id}`, { method: "DELETE" });
// ── Worksheets: the AI writes them from a chapter of an uploaded book, or from a model paper the parent uploads ──
export interface WorksheetQuestion { n: number; type: "objective" | "subjective" | "reasoning" | "application"; section: string; text: string; options: string[]; answer: string; marks: number; bloom: string; skills: string[] }
export interface Worksheet {
  id: string; title: string; subject: string; grade: string; chapter: string | null; source: "chapter" | "model_paper"; status: "making" | "ready" | "failed";
  error: string | null; question_count: number; child_id: string | null; created_at: string; mix?: Record<string, number>; questions?: WorksheetQuestion[];
}
export const listWorksheets = () => request<Worksheet[]>("guardian", "/worksheets");
export const getWorksheet = (id: string) => request<Worksheet>("guardian", `/worksheets/${id}`);
export const deleteWorksheet = (id: string) => request<void>("guardian", `/worksheets/${id}`, { method: "DELETE" });
export const makeWorksheet = (b: { subject?: string; chapter?: string; count?: number; child_id?: string; query?: string }) =>
  request<Worksheet>("guardian", "/worksheets/chapter", { method: "POST", body: JSON.stringify(b) });
export function makeWorksheetFromModel(fields: { files: File[]; subject: string; grade: string; count?: number; childId: string }) {
  const f = new FormData();
  fields.files.forEach((x) => f.append("files", x));
  f.set("subject", fields.subject); f.set("grade", fields.grade);
  if (fields.count) f.set("count", String(fields.count));
  if (fields.childId) f.set("child_id", fields.childId);
  return request<Worksheet>("guardian", "/worksheets/model", { method: "POST", body: f });
}
/** The PDF needs the login header, so fetch it and hand back a temporary address the browser can show. */
export async function textbookUrl(kind: "guardian" | "device", id: string): Promise<string> {
  const res = await fetch(`${BASE}/textbooks/${id}/file`, { headers: { Authorization: `Bearer ${getToken(kind) ?? ""}` } });
  if (!res.ok) throw new ApiError(res.status, "UNKNOWN", "I couldn't open that book.");
  return URL.createObjectURL(await res.blob());
}


// ── Namma Bengaluru: the neighbourhood on the idle screen ─────────────────────
export interface TownFriend { id: string; nick: string; avatar: string; x: number; z: number }
export interface TownNearby extends TownFriend { asked: boolean }
export interface TownChallenge { id: string; from: string; nick: string; kind: string; label: string; level: string; questions: string[] }
export interface TownResult { id: string; nick: string; label: string; score: number; of: number }
export interface TownSnapshot {
  friends: TownFriend[]; nearby: TownNearby[]; says: { id: string; nick: string; phrase: string; text: string }[]
  challenges: TownChallenge[]; results: TownResult[]; phrases: { id: string; text: string }[]; kinds: { id: string; label: string }[]; levels: string[]
}
export interface TownCast { id: string; name: string; emoji: string; x: number; place: string; role: "senior" | "junior"; age: number; setting: string | null; story: string; loves: string; home: string }
export const townWorld = () => request<{ friends: TownCast[]; note: string }>("device", "/town/world");
export const townTick = (childId: string, x: number, z: number, visible: boolean) => request<TownSnapshot>("device", `/town/${childId}/tick`, json({ x, z, visible }));
export const townSay = (childId: string, phrase: string) => request<{ ok: boolean }>("device", `/town/${childId}/say`, json({ phrase }));
export const townBefriend = (childId: string, id: string) => request<{ ok: boolean; message: string }>("device", `/town/${childId}/befriend`, json({ id }));
export const townGive = (childId: string, to: string, kind: string, level: string) => request<{ id: string; level: string }>("device", `/town/${childId}/challenge`, json({ to, kind, level }));
export const townTake = (childId: string, challengeId: string, answers: number[]) => request<{ score: number; of: number; right: number[] }>("device", `/town/${childId}/challenge/${challengeId}/answer`, json({ answers }));
export const townLeave = (childId: string) => request<void>("device", `/town/${childId}/leave`, { method: "POST" });

export interface TownFriendship { id: string; state: "active" | "approve_ask" | "needs_you" | "waiting_for_them"; name: string; avatar: string }
export interface TownChild { child_id: string; name: string; avatar: string; enabled: boolean; friends: TownFriendship[] }
export const townFriends = () => request<{ children: TownChild[] }>("guardian", "/town/friends").then((r) => r.children);
export const townEnable = (childId: string, enabled: boolean) => request<{ enabled: boolean }>("guardian", `/town/children/${childId}/enabled`, json({ enabled }));
export const townMakeCode = (childId: string) => request<{ code: string; child_name: string; expires_in_hours: number }>("guardian", `/town/children/${childId}/code`, { method: "POST" });
export const townJoin = (childId: string, code: string) => request<{ id: string; message: string }>("guardian", "/town/join", json({ child_id: childId, code }));
export const townApprove = (id: string) => request<{ status: string }>("guardian", `/town/friendships/${id}/approve`, { method: "POST" });
export const townEnd = (id: string) => request<void>("guardian", `/town/friendships/${id}`, { method: "DELETE" });
export const townLog = (childId: string) => request<{ entries: { kind: "entered" | "met" | "said"; with: string | null; detail: string | null; at: string | null }[] }>("guardian", `/town/log?child_id=${childId}`).then((r) => r.entries);

// Path builders for the ported street features
const kid = (childId: string, path = "") => `/kid/children/${childId}/adventure${path}`;
const hood = (childId: string, path = "") => `/kid/children/${childId}/neighbourhood${path}`;
const market = (childId: string, path = "") => `/kid/children/${childId}/market${path}`;
const showdown = (childId: string, path = "") => `/kid/children/${childId}/showdown${path}`;
const jobs = (childId: string, path = "") => `/kid/children/${childId}/jobs${path}`;
const race = (childId: string, path = "") => `/kid/children/${childId}/race${path}`;
const duel = (childId: string, path = "") => `/kid/children/${childId}/duel${path}`;
const play = (childId: string, path = "") => `/kid/children/${childId}/play${path}`;

// ── Ported from the ACI street: rides, quests, races, buddy challenges, Market Day, buddies ───────────



export interface ParentHomework {
  homework_id: string;
  title: string | null;
  subject: string | null;
  due_on: string | null;
  total: number;
  children: { child_id: string; name: string; solved: number; status: string }[];
}


export interface Correction {
  attempt_id: string; question_id: string; question: string | null; by: "child" | "guardian";
  read: string[]; said: string[]; state: string | null; review: "agreed" | "undone" | null; at: string | null; needs_look: boolean;
}

export const parentCorrect = (attemptId: string, lines: string[]) => request<Attempt>("guardian", `/family/attempts/${attemptId}/correct`, json({ lines }));

export const reviewCorrection = (attemptId: string, decision: "agree" | "undo") =>
  request<{ attempt_id: string; review: string }>("guardian", `/family/corrections/${attemptId}`, json({ decision }));


export const parentLogin = (email: string, password: string) =>
  request<{ access_token: string }>(null, "/auth/login", json({ email, password }));

/** A parent creates an account and is signed in. Children never do: a parent adds them afterwards. */
export const registerParent = (body: { name: string; email: string; password: string; adult: boolean; accept_terms: boolean; setup_code?: string }) =>
  request<{ access_token: string }>(null, "/auth/register", json(body));


export const parentHomework = () => request<{ homework: ParentHomework[] }>("guardian", "/homework");

export interface Hint { hint: string; level: number; asked: number; can_ask_again: boolean; repeated?: boolean; message?: string | null }

export interface StudyPage { id: string; title: string; subject: string | null; summary: string; key_terms: { term: string; meaning: string }[]; figures: string[] }

export interface StudyTurn { role: "student" | "tutor"; text: string }


export const askForHint = (stationId: string) =>
  request<Hint>("station", `/practice-stations/${stationId}/hint`, { method: "POST" });


export function scanPage(stationId: string, jpeg: Blob, replace = false): Promise<StudyPage> {
  const form = new FormData();
  form.append("image", jpeg, "page.jpg");
  form.append("replace", String(replace));
  return request<StudyPage>("station", `/practice-stations/${stationId}/page/scan`, { method: "POST", body: form });
}


export const getStudy = (stationId: string) =>
  request<{ pages: StudyPage[]; messages: StudyTurn[]; kind?: "homework" | "revise"; finished?: boolean; child_id?: string | null }>("station", `/practice-stations/${stationId}/page`);


export const finishReading = (stationId: string) =>
  request<{ finished: boolean }>("station", `/practice-stations/${stationId}/finish-reading`, { method: "POST" });


export function askAboutPage(stationId: string, input: { text?: string; audio?: Blob }): Promise<{ transcript: string; reply: string }> {
  const form = new FormData();
  if (input.text) form.append("text", input.text);
  if (input.audio) form.append("audio", input.audio, "question");
  return request("station", `/practice-stations/${stationId}/page/ask`, { method: "POST", body: form });
}


export const newStudySession = (stationId: string) =>
  request<void>("station", `/practice-stations/${stationId}/page`, { method: "DELETE" });

// ── Parent: write homework and manage its questions ──────────────────────────


export interface QuestionItem { id: string; position: number; text: string; final_answer: string | null; solution_steps: string[]; common_mistakes: string[] }

export interface NewQuestion { text: string; final_answer?: string | null; solution_steps?: string[]; common_mistakes?: string[] }


export const createHomework = (b: { title: string; subject: string; grade?: string | null; due_on?: string | null; child_id?: string | null; questions: NewQuestion[] }) =>
  request<{ homework_id: string; questions: number }>("guardian", "/homework", json(b));

export const listQuestions = (homeworkId: string) =>
  request<{ questions: QuestionItem[] }>("guardian", `/homework/${homeworkId}/questions`);

export const addQuestion = (homeworkId: string, q: NewQuestion) =>
  request<QuestionItem>("guardian", `/homework/${homeworkId}/questions`, json(q));

export const removeQuestion = (homeworkId: string, questionId: string) =>
  request<void>("guardian", `/homework/${homeworkId}/questions/${questionId}`, { method: "DELETE" });

// ── Building blocks: go back one step and check the basics ───────────────────


export interface StepBackProbe {
  status: "asked" | "understood" | "gap";
  level?: number;
  of?: number;
  skill?: string;
  why?: string;
  question?: string;
  kind?: "short" | "choice" | "free";
  choices?: string[];
  correct?: boolean;
  /** A short reminder of the skill, shown after a wrong answer. */
  teach?: string | null;
  message?: string | null;
  checked?: { skill: string; ok: boolean }[];
}


export const startStepBack = (stationId: string) =>
  request<StepBackProbe>("station", `/practice-stations/${stationId}/step-back`, { method: "POST" });

export const answerStepBack = (stationId: string, answer: string) =>
  request<StepBackProbe>("station", `/practice-stations/${stationId}/step-back/answer`, json({ answer }));


export interface AiUsage {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  usd: number;
  by_purpose: { purpose: string; model: string; calls: number; input_tokens: number; cached_tokens: number; output_tokens: number; usd: number }[];
  note: string;
}

export const getAiUsage = () => request<AiUsage>("guardian", "/ai-usage");

// ── The daily adventure (kid) and the family's growth and privacy controls (parent) ──


export interface PlanItem { id: string; type: string; title: string; label: string | null; status: "todo" | "done"; stars: number; review: boolean }

export interface Adventure {
  day: string; buddy: { name: string; emoji: string }; mood: string | null; stars: number; streak: number; done: number; total: number;
  can_add_more: boolean; items: PlanItem[];
}

export interface ActivityStep { index: number; prompt: string; kind: "choice" | "short" | "reflect"; choices: string[]; done: boolean }

export interface Activity {
  id: string; type: string; title: string; intro: string; passage?: string; closing?: string; status: string; speak?: boolean;
  steps?: ActivityStep[]; moods?: string[]; mood?: string | null;
}

export interface StepResult {
  done: boolean; kind: string; correct?: boolean; feedback: string; question?: string | null; hint?: string | null; answer?: string;
  concern?: boolean; heard?: string | null;
}

export interface Finish {
  score?: number; stars: number; praise?: string; closing?: string; already?: boolean;
  skill?: { label: string; level: string; secure: boolean; became_secure: boolean; next: string | null } | null;
}


export const getAdventure = (childId: string) => request<Adventure>("device", kid(childId));

export const getActivity = (childId: string, itemId: string) => request<Activity>("device", kid(childId, `/${itemId}`));

export function answerActivityStep(childId: string, itemId: string, step: number, input: { text?: string; audio?: Blob }): Promise<StepResult> {
  const form = new FormData();
  form.append("step", String(step));
  if (input.text) form.append("text", input.text);
  if (input.audio) form.append("audio", input.audio, "answer");
  return request<StepResult>("device", kid(childId, `/${itemId}/answer`), { method: "POST", body: form });
}

export const finishActivity = (childId: string, itemId: string) => request<Finish>("device", kid(childId, `/${itemId}/finish`), { method: "POST" });

export const postMood = (childId: string, mood: string) => request<{ mood: string; feedback: string }>("device", kid(childId, "/mood"), json({ mood }));

export const addMoreActivity = (childId: string, type: string) => request<{ id: string }>("device", kid(childId, "/more"), json({ type }));


export interface Growth {
  band: string; streak: number; stars: number;
  strands: { strand: string; working_on: string | null; skills: { key: string; label: string; mastery: number; level: string; secure: boolean; seen: number }[] }[];
  flags: { level: "note" | "high" | "mood"; text: string; day: string }[];
  explored: string[]; moods: { day: string; mood: string }[]; friend_chats?: FriendTranscript[];
  consent: { at: string | null; version: string | null };
}

export const getGrowth = (childId: string) => request<Growth>("guardian", `/children/${childId}/growth`);

export const setConsent = (childId: string, agree: boolean) => request<{ consented: boolean }>("guardian", `/children/${childId}/consent`, json({ agree }));

export const exportChild = (childId: string) => request<Record<string, unknown>>("guardian", `/children/${childId}/export`);

export const eraseChildData = (childId: string) =>
  request<{ skills: number; plans: number; attempts: number; photos: number; messages: number }>("guardian", `/children/${childId}/data`, { method: "DELETE" });

export const purgePhotos = () => request<{ retention_days: number; deleted: number }>("guardian", "/family/privacy/purge-photos", { method: "POST" });

// ── The neighbourhood: pretend friends to ask (seniors) and to help (juniors) ──


export interface StreetFriend {
  id: string; name: string; age: number; grade: number; role: "senior" | "junior"; home: string; place: string; x: number; emoji: string;
  story: string; loves: string; knows: string | null; label: string; can: "ask" | "help";
  setting?: "stall" | "bench" | "steps" | "play" | null; // how a place without its own model is drawn
}

export interface StreetInfo { name: string; from: number; to: number }

export interface World {
  city: string; street: string; note: string; label: string; friends: StreetFriend[]; chats_left: number;
  streets?: StreetInfo[]; // the lane is three streets end to end
  town?: Town; // the cross streets and the places along them: the street is built from this, and routes and directions use it
  festival?: number; // 0-3: how dressed up the street is, from the Street Showdowns the school has won
  me?: { name: string; avatar: string; grade: string | null; nickname: string }; // the child's own profile card (their real name is for their eyes only)
  classmates?: { enabled: boolean }; // real classmates can be seen on the street (a parent switched it on)
  lesson_today?: { title: string; available: boolean } | null; // something the child read today that a little friend can ask about
  today: { id: string; friend_id: string; mode: string; status: string; stars: number }[];
}

export interface SceneLine { who: "senior" | "junior"; name: string; emoji: string; text: string }

export interface Scene { title: string; topic: string; takeaway: string; label: string; lines: SceneLine[] }

export interface FriendChatView {
  id: string; friend: StreetFriend; mode: "ask" | "help"; status: string; gets_it: boolean; turns: { role: "child" | "friend"; text: string }[];
  turns_left: number; can_finish: boolean; ambiguous: boolean;
}

export interface SayResult { reply: string; gets_it: boolean; turns_left: number; friend_name: string; concern?: boolean; private?: boolean; off_topic?: boolean; ended?: boolean; heard?: string | null }

export interface ChatFinish {
  mode: "ask" | "help"; friend_name: string; stars: number; score: number | null; gets_it: boolean; praise?: string; already?: boolean;
  criteria: { text: string; met: boolean }[]; skill: { label: string; level: string; secure: boolean } | null;
}


export const getWorld = (childId: string) => request<World>("device", hood(childId));

export const getScene = (childId: string, friendId: string) => request<Scene>("device", hood(childId, `/${friendId}/scene`));

export const startFriendChat = (childId: string, friendId: string, mode: "ask" | "help") =>
  request<FriendChatView>("device", hood(childId, `/${friendId}/start`), json({ mode }));

export function sayToFriend(childId: string, chatId: string, input: { text?: string; audio?: Blob }): Promise<SayResult> {
  const form = new FormData();
  if (input.text) form.append("text", input.text);
  if (input.audio) form.append("audio", input.audio, "say");
  return request<SayResult>("device", hood(childId, `/chat/${chatId}/say`), { method: "POST", body: form });
}

export const finishFriendChat = (childId: string, chatId: string) => request<ChatFinish>("device", hood(childId, `/chat/${chatId}/finish`), { method: "POST" });


export interface FriendTranscript { day: string; friend: string; mode: string; stars: number; gets_it: boolean; turns: { role: string; text: string }[] }


// ─── WhatsApp inbox: a parent forwards homework to our number ───────────────


export interface InboxItem {
  id: string; at: string | null;
  status: "received" | "processing" | "ready" | "held" | "failed" | "needs_child" | "ignored";
  kind: "worksheet" | "revise" | "other" | null; title: string | null; subject: string | null; due_on: string | null;
  questions: number; held_reason: string | null; notes: string | null; child: string | null; homework_id: string | null;
  preview: string | null; files: number;
}

export interface WhatsAppStatus {
  enabled: boolean; configured: boolean; connected: boolean; phone: string | null; number: string | null;
  sandbox_join: string | null; replies_on: boolean; inbox: InboxItem[];
}

export const getWhatsApp = () => request<WhatsAppStatus>("guardian", "/family/whatsapp");

export const whatsappLinkCode = () =>
  request<{ code: string; expires_at: string; number: string | null; sandbox_join: string | null }>("guardian", "/family/whatsapp/link-code", { method: "POST" });

export const disconnectWhatsApp = () => request<void>("guardian", "/family/whatsapp", { method: "DELETE" });

export const approveInbox = (id: string) => request<{ homework_id: string; status: string }>("guardian", `/family/inbox/${id}/approve`, { method: "POST" });

export const discardInbox = (id: string) => request<void>("guardian", `/family/inbox/${id}`, { method: "DELETE" });


// ─── Ride fares: a maths question before a metro or auto ride ───────────────
export type FareKind = "metro" | "auto";
/** The only places a fare may name: nothing a child types reaches a question. */
export const FARE_PLACES = ["Market Street", "Lake Road", "School Lane"] as const;

export interface FareState { label: string; kind: FareKind; order: MarketOrder | null; fares_left: number }

export const getFare = (childId: string, kind: FareKind, to: string) => request<FareState>("device", `/kid/children/${childId}/ride/fare`, json({ kind, to }));

// ─── Market Day: maths orders at a stall ────────────────────────────────────
export interface MarketOrder {
  id: string; text: string; unit: "₹" | "cm" | "m" | null; stall: string; customer: { name: string; emoji: string }; tries: number; hint: string | null; level: number;
  options?: string[] | null; // a multiple-choice question: answered by tapping one, which sends its position
  subject?: "maths" | "science" | "life";
}

export interface MarketState {
  label: string; open: boolean; order: MarketOrder | null; closing: boolean; streak: number;
  today: { served: number; done: number; cap: number; tips: number; shift: { done: number; of: number } };
  stall: { title: string; level: number; served_total: number; next_at: number | null };
  team: { enabled: boolean; served?: number; goal?: number }; // a school's street-fair meter: numbers only
}

export interface MarketAnswer { correct: boolean; done: boolean; message: string; hint?: string; tries_left?: number; revealed?: boolean; answer?: string; explain?: string | null; tip?: number }

export interface MarketHint { done: boolean; hint?: string; revealed?: boolean; answer?: string; explain?: string; message?: string }


export const getMarket = (childId: string) => request<MarketState>("device", market(childId));

export const answerOrder = (childId: string, orderId: string, answer: string) => request<MarketAnswer>("device", market(childId, `/order/${orderId}/answer`), json({ answer }));

export const hintOrder = (childId: string, orderId: string) => request<MarketHint>("device", market(childId, `/order/${orderId}/hint`), { method: "POST" });
/** The screen is now showing this question: starts the clock for how long the child takes. Said once per question. */
export const shownOrder = (childId: string, orderId: string) => request<{ ok: boolean }>("device", market(childId, `/order/${orderId}/shown`), { method: "POST" });

export const skipOrder = (childId: string, orderId: string) => request<{ done: boolean; message: string }>("device", market(childId, `/order/${orderId}/skip`), { method: "POST" });

// ─── Street Showdown: a school's live round, against one clock ──────────────
export interface ShowdownState {
  label: string; status: "none" | "running" | "won" | "timeup"; rounds_left: number; can_start: boolean;
  showdown: { round: number; length: number; goal: number; served: number; players: number; ends_in: number } | null; // numbers only: never names or scores
  you: { joined: boolean; done: number; of: number; served: number };
  order: MarketOrder | null; festival: { level: number; wins: number; next_at: number | null };
}

export const getShowdown = (childId: string) => request<ShowdownState>("device", showdown(childId));

export const startShowdown = (childId: string) => request<ShowdownState>("device", showdown(childId, "/start"), { method: "POST" });

export const joinShowdown = (childId: string) => request<ShowdownState>("device", showdown(childId, "/join"), { method: "POST" });

// ─── Delivery jobs: an order arrives, is collected at one place and handed over at another ─────────────
export interface JobPlace { id: string; name: string; kind: string; emoji: string; street: string; street_name: string; x: number; z: number }

export interface JobStage {
  i: number; type: "visit" | "spot" | "event"; reached: boolean; done: boolean;
  label?: string | null; // what the child is doing here, in words ("Pay for the lemons")
  role?: "pickup" | "dropoff" | "errand" | "spot"; place?: JobPlace; // a visit: the shop or door
  at?: { x: number; z: number; name: string }; // a spot or an event: the corner where something happens
  story?: string | null; // a Street Quest chapter, told on arriving
}

export interface Job {
  id: string; status: "offered" | "active" | "delivered"; template: string; title: string; emoji: string; item: string;
  quest?: boolean; // today's Street Quest
  page?: QuestPage | null; // the page the mystery is about, when it is made from one the child scanned
  story?: string | null; mission?: boolean; // a mission is a knowledge quest: the story says why the child is going
  current: number | null; stages: JobStage[]; steps: number; tips_up_to: number; tip: number;
  route: [number, number][]; // pickup to dropoff, along the streets
  challenge: MarketOrder | null; // the question at the place the child has reached: only sent once they are there
  situation: { title: string; scene: string; options: string[] } | null; // the real-life moment: only sent once they are at the corner
}
/** The page (or homework) a mystery is about: its title, and the topic the AI found once the mystery exists. */
export interface QuestPage { title: string; topic: string; subject: string }

export interface QuestState {
  status: "available" | "offered" | "active" | "done";
  page: QuestPage | null;
  done: { title: string | null; emoji: string | null; outro: string | null } | null;
  stamps: number; per_landmark: number;
  landmarks: { name: string; emoji: string; line: string }[];
  next: { name: string; emoji: string; need: number } | null;
}

export interface JobsState {
  label: string; offer: Job | null; active: Job | null; can_offer: boolean;
  today: { delivered: number; tips: number; cap: number };
  quest?: QuestState; // the Street Quest and the stamp book
}

export interface EventFeedback { score: 0 | 1 | 2; message: string; best: string; lesson: string; skill: string; state: JobsState }


export const getJobs = (childId: string) => request<JobsState>("device", jobs(childId));

export const offerJob = (childId: string) => request<JobsState>("device", jobs(childId, "/offer"), { method: "POST" });

export const startQuest = (childId: string) => request<JobsState>("device", jobs(childId, "/quest"), { method: "POST" });

export const acceptJob = (childId: string, id: string) => request<JobsState>("device", jobs(childId, `/${id}/accept`), { method: "POST" });

export const declineJob = (childId: string, id: string) => request<JobsState>("device", jobs(childId, `/${id}/decline`), { method: "POST" });

export const reachStage = (childId: string, id: string, stage: number) => request<JobsState>("device", jobs(childId, `/${id}/reach`), json({ stage }));

export const answerEvent = (childId: string, id: string, stage: number, choice: number) => request<EventFeedback>("device", jobs(childId, `/${id}/event`), json({ stage, choice }));

export const abandonJob = (childId: string, id: string) => request<JobsState>("device", jobs(childId, `/${id}/abandon`), { method: "POST" });

// ─── How a child is learning, in plain words, for their parent ──────────────
export interface LearningSubject { subject: string; title: string; strong: string[]; building: string[]; note: string | null; working_above_grade: boolean; working_below_grade: boolean }

export interface Learning { has_data: boolean; answers: number; subjects: LearningSubject[]; habits: string[]; note: string }

export const getLearning = (childId: string) => request<Learning>("guardian", `/children/${childId}/learning`);

// ── Buddies: two children paired by both parents (the code goes from one grown-up to the other) ──


export interface BuddyInfo { id: string; avatar: string; nickname: string; created_at: string | null }

export interface BuddyList { buddies: BuddyInfo[]; pending_invite_until: string | null; max: number }

export interface KidBuddy { id: string; avatar: string; nickname: string; here: boolean }

export const makeBuddyInvite = (childId: string) =>
  request<{ code: string; expires_at: string }>("guardian", `/children/${childId}/buddy-invites`, { method: "POST" });

export const acceptBuddyInvite = (childId: string, code: string) =>
  request<BuddyInfo>("guardian", "/buddy-invites/accept", json({ code, child_id: childId }));

export const parentBuddies = (childId: string) => request<BuddyList>("guardian", `/children/${childId}/buddies`);

export const endBuddy = (buddyId: string) => request<void>("guardian", `/buddies/${buddyId}`, { method: "DELETE" });

export const kidBuddies = (childId: string) => request<{ buddies: KidBuddy[] }>("device", `/kid/children/${childId}/buddies`);

// ── Buddy Race: a car two buddies drive together; it moves when both have answered ──


export interface RaceCar { level: number; name: string; races: number }

export interface RaceState {
  label: string;
  status: "none" | "lobby" | "running" | "finished" | "timeup";
  buddy_id?: string; role?: "starter" | "guest";
  buddy?: { avatar: string; nickname: string };
  checkpoints?: number; progress?: number; length?: number; ends_in?: number; lobby_ends_in?: number;
  you?: { done: number }; buddy_done?: number; waiting?: boolean;
  order?: MarketOrder | null; car?: RaceCar; reward?: { car: RaceCar; street_win: boolean };
}

export const getRace = (childId: string) => request<RaceState>("device", race(childId));

export const startRace = (childId: string, buddyId: string) => request<RaceState>("device", race(childId, "/start"), json({ buddy_id: buddyId }));

export const joinRace = (childId: string) => request<RaceState>("device", race(childId, "/join"), { method: "POST" });

export const cancelRace = (childId: string) => request<RaceState>("device", race(childId, "/cancel"), { method: "POST" });

// ── Buddy Challenge: each buddy learns half a concept, sends the other a challenge (menu picks only), and they finish together ──


export interface DuelConcept { key: string; title: string; emoji: string; tagline: string; halves: string[] }

export interface DuelCard { title: string; steps: string[]; example: string }

export interface DuelMenu { levels: string[]; stories: string[]; cheers: string[]; picks: number }

export type DuelPhase = "waiting" | "invited" | "learn" | "make" | "waiting_challenge" | "answer" | "waiting_buddy" | "finishing" | "finished";

export interface DuelState {
  label: string; concepts: DuelConcept[];
  status: "none" | "lobby" | "running" | "finished";
  buddy_id?: string; role?: "starter" | "guest"; phase?: DuelPhase;
  buddy?: { avatar: string; nickname: string };
  concept?: { key: string; title: string; emoji: string; tagline: string };
  my_half?: DuelCard; buddy_half?: DuelCard;
  order?: MarketOrder | null; menu?: DuelMenu | null; previews?: string[] | null; cheer?: string | null;
  stickers?: string[]; buddy_step?: "reading" | "making" | "answering" | "done" | null;
}

export const getDuel = (childId: string) => request<DuelState>("device", duel(childId));

export const startDuel = (childId: string, buddyId: string, concept: string) => request<DuelState>("device", duel(childId, "/start"), json({ buddy_id: buddyId, concept }));

export const joinDuel = (childId: string) => request<DuelState>("device", duel(childId, "/join"), { method: "POST" });

export const readyDuel = (childId: string) => request<DuelState>("device", duel(childId, "/ready"), { method: "POST" });

export const sendDuel = (childId: string, picks: { level: number; pick: number; story: number; cheer: number }) => request<DuelState>("device", duel(childId, "/send"), json(picks));

export const cancelDuel = (childId: string) => request<DuelState>("device", duel(childId, "/cancel"), { method: "POST" });

// ── Street game ──────────────────────────────────────────────────────────────
export interface PlayState {
  free_runs: number; runs_left: number; runs_used: number; locked: boolean; best: number;
  homework: { id: string; title: string; subject: string | null; unlocked: boolean }[];
  notebook_available: boolean; can_skip: boolean; skips_left: number;
  rewards: { homework: number; notebook: number; skip: number };
}

export interface PlayVerdict { ok: boolean; reason: string | null; visible: number; answered: number; matches: string; note: string; message: string }

export const getPlay = (childId: string) => request<PlayState>("device", play(childId));

export const startRun = (childId: string) => request<PlayState & { run_id: string }>("device", play(childId, "/run"), { method: "POST" });

export const finishRun = (childId: string, runId: string, r: { score: number; distance: number; coins: number; ms: number }) =>
  request<PlayState & { score: number; distance: number; coins: number; new_best: boolean }>("device", play(childId, `/run/${runId}/finish`), json({ score: r.score, distance: r.distance, coins: r.coins, duration_ms: r.ms }));

export function unlockWithPage(childId: string, photo: Blob, homeworkId?: string) {
  const form = new FormData();
  form.append("photo", photo, "page.jpg");
  if (homeworkId) form.append("homework_id", homeworkId);
  return request<PlayState & { ok: boolean; runs: number; verdict: PlayVerdict }>("device", play(childId, "/unlock/page"), { method: "POST", body: form });
}

export const unlockSkip = (childId: string) => request<PlayState & { runs: number }>("device", play(childId, "/unlock/skip"), { method: "POST" });

// ── First boot of a Drishti Home box ─────────────────────────────────────────


export interface SetupCheck { id: string; label: string; state: "ok" | "warn" | "fail"; detail: string }

export interface SetupStatus { first_run: boolean; code_required: boolean; checks: SetupCheck[] }


export const setupStatus = () => request<SetupStatus>(null, "/setup/status");

/** One photo from the box's USB camera, so a parent can see the desk before a child does. Only works while the box has no family yet. */
export async function setupSnapshot(): Promise<Blob> {
  const res = await fetch(`${BASE}/setup/camera/snapshot?t=${Date.now()}`, { cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(res.status, body.error ?? "UNKNOWN", body.message ?? res.statusText);
  }
  return res.blob();
}
