import { ApiError, gradeHomework, scanHomework, type LocalGrade, type PageScan } from "@/lib/api";
import { NotebookReader, photograph, thumbnail } from "@/lib/notebook";

type Options = {
  video: HTMLVideoElement;
  stationId: string;
  questionId: string;
  previousAnswer?: string;
  signal: AbortSignal;
  onStatus: (message: string) => void;
  onRead: (scan: PageScan) => void;
  onGrade: (grade: LocalGrade, value: string) => void;
  onError: (error: unknown) => void;
};

const hints = {
  unclear: "Show one clear number or equation. You can also switch to manual mode.",
  previous: "Show your new answer. If it’s the same number, write the full equation.",
  repeat: "I’ve checked that number. Show me your correction when you’re ready.",
  confirming: "Hold still while I read it once more…",
};

/** Only one request at a time. Keep sampling motion during OCR so a late read
 * can't confirm an answer while the child is changing the page. */
export function autoRead({
  video, stationId, questionId, previousAnswer, signal, onStatus, onRead, onGrade, onError,
}: Options) {
  const reader = new NotebookReader();
  const small = document.createElement("canvas");
  const page = document.createElement("canvas");
  let busy = false;
  const active = () => !signal.aborted && !document.hidden;
  const steady = () => {
    const frame = thumbnail(video, small);
    return frame && reader.ready(frame, performance.now());
  };

  async function tick() {
    if (!active() || video.readyState < 2 || !steady() || busy) return;
    busy = true;
    try {
      onStatus("Reading your page…");
      const photo = await photograph(video, page);
      if (!active()) return;
      const scan = await scanHomework(stationId, photo, signal);
      if (!active()) return;
      if (!steady()) return onStatus("Hold the page still for a moment.");
      onRead(scan);
      const choice = reader.read(scan, performance.now(), previousAnswer);
      if (choice.status !== "grade") return onStatus(hints[choice.status]);

      onStatus("Checking your answer…");
      const grade = await gradeHomework(stationId, questionId, choice.line, crypto.randomUUID(), {
        automatic: true, signal,
      });
      if (!active()) return;
      reader.markChecked(choice.value);
      onStatus(grade.correct ? "" : hints.repeat);
      onGrade(grade, choice.value);
    } catch (error) {
      if (!active()) return;
      reader.read(null, performance.now());
      if (error instanceof ApiError && [400, 422].includes(error.status)) onStatus(error.message);
      else onError(error);
    } finally {
      busy = false;
    }
  }

  const timer = window.setInterval(tick, 400);
  signal.addEventListener("abort", () => window.clearInterval(timer), { once: true });
}
