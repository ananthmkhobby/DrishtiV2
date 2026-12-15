/**
 * Turns the backend's graded attempt into what the student should see.
 * Pure functions only: no React, no network.
 */
import type { Attempt, MistakeMark } from "./api";

export type Tone = "idle" | "working" | "good" | "check" | "retake" | "done" | "help";

export interface StepView {
  text: string;
  mark: "ok" | "wrong" | "pending";
  /** How sure the reader was of this line, 0 to 1, when it said. */
  conf?: number;
}

export interface Coach {
  tone: Tone;
  headline: string;
  detail?: string;
  /** Socratic question shown before any hint. */
  question?: string;
  hint?: string;
  steps: StepView[];
  /** Counter-question is waiting for the student to move on to the hint. */
  canAskHint: boolean;
  /** The guided rounds are over: show the answer (and the question is marked for revision). */
  handOver?: boolean;
}

const RESTING = "My helper is resting for a little while. Keep going on paper, and show a grown-up.";
export const IDLE: Coach = { tone: "idle", headline: "Start writing", detail: "Hold the page in view. I'll follow along.", steps: [], canAskHint: false };
const READING: Coach = { tone: "working", headline: "Reading your work…", steps: [], canAskHint: false };

/** True when this is real guidance (on track, check, solved, needs a grown-up) that should stay on screen until replaced. */
export const isGuidance = (c: Coach) => c.tone === "good" || c.tone === "check" || c.tone === "done" || c.tone === "help";

/** A short message for a look that gave no usable answer (blurry, too dark, unreadable). Null when the look was fine. */
export function noteFor(a: Attempt): string | null {
  if (a.status === "failed") return a.error_message === "ai_resting" ? RESTING : "I couldn't read that one. Looking again soon.";
  if (a.capture_quality_status?.startsWith("rejected_")) return RETAKE[a.capture_quality_reason ?? ""] ?? "Move the page into view and hold it steady.";
  return "I can't read that clearly. Write a little bigger.";
}

const RETAKE: Record<string, string> = {
  blurry: "The page is blurry. Hold steady for a moment.",
  blur: "The page is blurry. Hold steady for a moment.",
  dark: "It's too dark. Add some light.",
  too_dark: "It's too dark. Add some light.",
  glare: "There's glare on the page. Tilt it a little.",
  blank: "I can't see any writing yet.",
  empty: "I can't see any writing yet.",
};

/** The circle for the child's mistake, when the server found exactly where it is. */
export function mistakeOf(a: Attempt): { attemptId: string; mark: MistakeMark } | null {
  const i = a.error_step_index;
  if (i == null || a.status !== "complete") return null;
  const mark = (a.recognized_steps ?? [])[i]?.mark;
  const ok = mark && Array.isArray(mark.box) && mark.box.length === 4 && mark.box.every((n) => typeof n === "number");
  return ok ? { attemptId: a.attempt_id, mark: mark as MistakeMark } : null;
}

export function stepViews(a: Attempt): StepView[] {
  const steps = (a.recognized_steps ?? []).filter((s) => typeof s.text === "string" && s.text);
  const bad = a.error_step_index;
  const solved = a.student_state === "solved";
  return steps.map((s, i) => {
    const c = typeof s.confidence === "number" ? s.confidence : undefined;
    return {
      text: s.text as string,
      conf: c === undefined ? undefined : c > 1 ? c / 100 : c,
      mark: bad != null && i === bad ? "wrong" : bad != null && i > bad ? "pending" : solved || bad == null || i < bad ? "ok" : "pending",
    };
  });
}

const NOTHING_YET = new Set(["no_progress_made", "no_relevant_content", "insufficient_explanation", "insufficient_information", "off_topic_content"]);

// The photo had no page in it (a wall, the room, a face): nothing was read, so say what is wrong with the picture, not the child's work.
const NO_PAGE = new Set(["off_topic_content", "capture_illegible", "no_relevant_content"]);

export function toCoach(a: Attempt | null | undefined): Coach {
  if (!a) return IDLE;
  if (a.status === "processing") return READING;
  if (a.status === "failed" && a.error_message === "ai_resting") {
    return { tone: "retake", headline: "My helper is resting", detail: "I can't check your writing right now. Keep going on paper, and show a grown-up, or try again soon.", steps: [], canAskHint: false };
  }
  if (a.status === "failed") {
    return { tone: "retake", headline: "Something went wrong", detail: "I'll try again on the next look.", steps: [], canAskHint: false };
  }

  const rejected = a.capture_quality_status?.startsWith("rejected_");
  if (rejected) {
    const reason = a.capture_quality_reason ?? "";
    return { tone: "retake", headline: "Let me see that again", detail: RETAKE[reason] ?? "Move the page into view and hold it steady.", steps: [], canAskHint: false };
  }

  const steps = stepViews(a);
  if (steps.length === 0 && NO_PAGE.has(a.validation_reason_code ?? "") && a.student_state !== "solved") {
    return { tone: "retake", headline: "I can't see your notebook", detail: "Tilt the phone down so the page fills the picture, or tap Flip camera.", steps, canAskHint: false };
  }
  // Something was read, but a second, independent reading of the page did not agree with it (a page held at a slant turns a + into a x):
  // nothing is graded on a guess, so ask for a straighter photo instead of calling the child's writing unclear.
  if (a.validation_reason_code === "capture_illegible" && steps.length > 0 && a.student_state !== "solved") {
    return { tone: "retake", headline: "I'm not sure I read that right", detail: "Hold the page flat and straight, with the writing level, then tap Check again.", steps, canAskHint: false };
  }
  switch (a.student_state) {
    case "solved":
      return { tone: "done", headline: "You got it!", detail: "Every step leads to the answer.", steps, canAskHint: false };
    case "progressing":
      // "progressing" also covers work the grader could not credit yet: no praise for that.
      if (NOTHING_YET.has(a.validation_reason_code ?? "")) {
        return { tone: "working", headline: "I can't see an answer yet", detail: "Write what you know, even a little. Or say hint and I'll give you a clue.", steps, canAskHint: false };
      }
      return { tone: "good", headline: "Looking good", detail: "Keep going. Your steps make sense so far.", steps, canAskHint: false };
    case "stuck":
    case "misconception": {
      // Guided help: what the child wrote, the textbook's idea, and one question that leads on.
      if (a.hint_text && a.hint_level && !a.counter_question) {
        return { tone: "check", headline: "Let's work it out together", hint: a.hint_text, steps, canAskHint: false };
      }
      if (a.validation_reason_code === "non_answer") {
        return { tone: "check", headline: "That's okay, let's start together", detail: "Not knowing is fine. Here is a small clue.", hint: a.hint_text ?? undefined, steps, canAskHint: false };
      }
      const waiting = !!a.counter_question && a.explanation_outcome == null;
      const where = a.error_step_index != null ? `Check step ${a.error_step_index + 1}.` : "Check your last step.";
      return {
        tone: "check",
        headline: where,
        question: waiting ? (a.counter_question ?? undefined) : undefined,
        hint: a.hint_text ?? undefined,
        steps,
        canAskHint: waiting,
      };
    }
    case "revision":
      return { tone: "help", headline: "Let's look at the answer together", detail: a.hint_text ?? "You worked hard on this one.", steps, canAskHint: false, handOver: true };
    case "guardian_required":
      return { tone: "help", headline: "Let's get a grown-up", detail: "This one needs a person. Ask your parent or guardian to sit with you.", steps, canAskHint: false };
    default:
      return { tone: "working", headline: "Can't quite read that", detail: "Write a little bigger and keep the page flat.", steps, canAskHint: false };
  }
}

/**
 * Fraction (0..1) of pixels whose brightness moved by more than `delta` between two
 * grayscale thumbnails. A newly written line changes a few pixels a lot; a hand's shadow
 * or lighting drift changes many a little, so this beats a mean difference at telling "new writing".
 */
export function frameDiff(a: Uint8Array, b: Uint8Array, delta = 30): number {
  if (a.length !== b.length || a.length === 0) return 1;
  let changed = 0;
  for (let i = 0; i < a.length; i++) if (Math.abs(a[i] - b[i]) > delta) changed++;
  return changed / a.length;
}
