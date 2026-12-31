import type { PageScan } from "./api";

const THUMB_W = 96;
const THUMB_H = 54;

export function thumbnail(video: HTMLVideoElement, canvas: HTMLCanvasElement): Uint8Array | null {
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx || !video.videoWidth) return null;
  canvas.width = THUMB_W;
  canvas.height = THUMB_H;
  ctx.drawImage(video, 0, 0, THUMB_W, THUMB_H);
  const { data } = ctx.getImageData(0, 0, THUMB_W, THUMB_H);
  const gray = new Uint8Array(THUMB_W * THUMB_H);
  for (let i = 0; i < gray.length; i++) gray[i] = (data[i * 4] * 77 + data[i * 4 + 1] * 150 + data[i * 4 + 2] * 29) >> 8;
  return gray;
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

export async function photograph(video: HTMLVideoElement, page: HTMLCanvasElement) {
  const scale = Math.min(1, 1920 / Math.max(video.videoWidth, video.videoHeight));
  page.width = Math.round(video.videoWidth * scale);
  page.height = Math.round(video.videoHeight * scale);
  const context = page.getContext("2d");
  if (!context || !page.width || !page.height) throw new Error("Camera unavailable");
  context.drawImage(video, 0, 0, page.width, page.height);
  const jpeg = await new Promise<Blob | null>((resolve) => page.toBlob(resolve, "image/jpeg", 0.95));
  if (!jpeg) throw new Error("Capture failed");
  return jpeg;
}

// Automatic mode only considers one isolated answer. The API still validates
// the whole expression against the current question before counting a try.
function candidate(scan: PageScan) {
  if (scan.lines.length !== 1) return null;
  const { text, conf, unclear } = scan.lines[0];
  const line = text.trim().replaceAll("−", "-").replaceAll("＝", "=");
  const parts = line.split("=");
  if (unclear || parts.length > 2 || !Number.isFinite(conf) || conf < (parts.length === 1 ? 0.9 : 0.82)) return null;
  const value = parts.at(-1)!.trim();
  if (!/^[+-]?(?:\d+|\d*\.\d+)(?:\s*\/\s*[+-]?(?:\d+|\d*\.\d+))?$/.test(value)) return null;
  return { line, key: line.replace(/\s/g, "").replace(/[×X*]/g, "x"), value: value.replace(/\s/g, "") };
}

/** One reader per camera run. Keep motion detection in the browser, even while OCR is busy. */
export class NotebookReader {
  private anchor: Uint8Array | null = null;
  private steadySince = 0;
  private nextRead = 0;
  private pending = "";
  private lastCheckedFrame: Uint8Array | null = null;
  private readingFrame: Uint8Array | null = null;
  private checked = new Set<string>();

  ready(frame: Uint8Array, now: number) {
    if (!this.anchor || frameDiff(frame, this.anchor) > 0.02) {
      this.anchor = frame;
      this.steadySince = now;
      this.pending = "";
      this.nextRead = 0;
    }
    if (this.lastCheckedFrame) {
      if (frameDiff(frame, this.lastCheckedFrame) < 0.002) return false;
      this.lastCheckedFrame = null;
      this.nextRead = 0;
      this.steadySince = now;
      this.anchor = frame;
    }
    return now - this.steadySince >= 1200 && now >= this.nextRead;
  }

  read(scan: PageScan | null, now: number, previousAnswer?: string) {
    const item = scan && candidate(scan);
    const first = this.pending;
    this.pending = "";
    this.nextRead = now + 3500;
    if (!item) return { status: "unclear" } as const;
    // A bare number left in view when Next was pressed belongs to the last question.
    if (item.value === previousAnswer && !item.line.includes("=")) return { status: "previous" } as const;
    if (this.checked.has(item.value)) {
      this.lastCheckedFrame = this.anchor;
      return { status: "repeat" } as const;
    }
    if (first !== item.key) {
      this.pending = item.key;
      this.nextRead = now + 800;
      return { status: "confirming" } as const;
    }
    this.readingFrame = this.anchor;
    return { status: "grade", ...item } as const;
  }

  markChecked(value: string) {
    this.checked.add(value);
    // The child may already have moved the page while the grade was in flight.
    this.lastCheckedFrame = this.readingFrame;
    this.readingFrame = null;
  }
}
