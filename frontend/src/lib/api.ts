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
}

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

export interface Step {
  text?: string;
  [k: string]: unknown;
}

export interface Attempt {
  attempt_id: string;
  question_id: string;
  status: "processing" | "complete" | "failed" | string;
  capture_quality_status: string | null;
  capture_quality_reason: string | null;
  recognized_steps: Step[] | null;
  error_step_index: number | null;
  student_state: string | null;
  counter_question: string | null;
  explanation_outcome: string | null;
  hint_text: string | null;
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

export const linkTablet = (code: string) =>
  request<{ access_token: string }>(null, "/auth/link", json({ code }));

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

export function uploadAttempt(stationId: string, jpeg: Blob): Promise<Attempt> {
  const form = new FormData();
  form.append("image", jpeg, "page.jpg");
  return request<Attempt>("station", `/practice-stations/${stationId}/attempts`, { method: "POST", body: form });
}

export const getAttempt = (id: string) => request<Attempt>("station", `/practice-attempts/${id}`);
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
}
export const independence = (childId: string) => request<Independence>("guardian", `/children/${childId}/independence`);
export const tonight = () => request<{ children: Tonight[] }>("guardian", "/family/tonight");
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

export const revealAnswer = (stationId: string) =>
  request<{ answer: string; steps: string[] }>("station", `/practice-stations/${stationId}/reveal`, { method: "POST" });

export const updateChild = (id: string, body: { reward_minutes?: number; reward_label?: string; answer_after_tries?: number }) =>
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
