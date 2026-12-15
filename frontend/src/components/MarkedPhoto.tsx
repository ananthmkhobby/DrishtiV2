"use client";
import { useEffect, useRef, useState } from "react";
import { attemptPhotoUrl, type MistakeMark } from "@/lib/api";

/**
 * The child's own page with the one wrong spot circled, like a teacher's pen. The photo is the one the server graded, so the box
 * from the server lands on the right place. Only the part of the page around the mistake is shown, large enough to see.
 */
export function MarkedPhoto({ attemptId, mark, onImage }: { attemptId: string; mark: MistakeMark; onImage?: (jpegDataUrl: string) => void }) {
  const canvas = useRef<HTMLCanvasElement | null>(null);
  const [failed, setFailed] = useState(false);
  const onImageRef = useRef(onImage);
  useEffect(() => { onImageRef.current = onImage; });
  const boxKey = mark.box.join(",");

  useEffect(() => {
    let url = "";
    let live = true;
    setFailed(false); // eslint-disable-line react-hooks/set-state-in-effect -- a new photo starts clean
    (async () => {
      try {
        url = await attemptPhotoUrl(attemptId);
        const img = new Image();
        img.src = url;
        await img.decode();
        const el = canvas.current;
        if (!live || !el) return;
        const [x1, y1, x2, y2] = mark.box.map((v, i) => (v / 1000) * (i % 2 ? img.naturalHeight : img.naturalWidth));
        const bw = Math.max(x2 - x1, 24), bh = Math.max(y2 - y1, 24);
        // a window around the mistake: wide enough to read the line, tall enough to see a little above and below
        let w = Math.min(img.naturalWidth, Math.max(bw * 4.5, img.naturalWidth * 0.5));
        let h = Math.min(img.naturalHeight, w * 0.62);
        h = Math.max(h, bh * 3);
        w = Math.min(img.naturalWidth, Math.max(w, h * 1.4));
        const cx = (x1 + x2) / 2, cy = (y1 + y2) / 2;
        const sx = Math.min(Math.max(0, cx - w / 2), img.naturalWidth - w);
        const sy = Math.min(Math.max(0, cy - h / 2), img.naturalHeight - h);
        const out = 960;
        el.width = out;
        el.height = Math.round((out * h) / w);
        const g = el.getContext("2d");
        if (!g) return;
        g.drawImage(img, sx, sy, w, h, 0, 0, el.width, el.height);
        const k = el.width / w;
        const ex = (cx - sx) * k, ey = (cy - sy) * k;
        const rx = Math.max((bw * k) / 2 * 1.35, 34), ry = Math.max((bh * k) / 2 * 1.5, 30);
        // a hand-drawn circle: a slightly wobbly loop that overshoots where it closes, in a pen red
        g.lineWidth = Math.max(5, el.width / 150);
        g.strokeStyle = "#d62828";
        g.lineCap = "round";
        g.beginPath();
        const turns = 1.12, steps = 90, start = -2.4;
        for (let i = 0; i <= steps; i++) {
          const t = start + (i / steps) * Math.PI * 2 * turns;
          const wob = 1 + 0.045 * Math.sin(t * 3 + 1) + (i / steps) * 0.07;
          const x = ex + Math.cos(t) * rx * wob, y = ey + Math.sin(t) * ry * wob;
          if (i === 0) g.moveTo(x, y); else g.lineTo(x, y);
        }
        g.stroke();
        // a smaller copy for the big screen: it has to fit in one message
        const small = document.createElement("canvas");
        small.width = 720;
        small.height = Math.round((720 * el.height) / el.width);
        small.getContext("2d")?.drawImage(el, 0, 0, small.width, small.height);
        onImageRef.current?.(small.toDataURL("image/jpeg", 0.55));
      } catch {
        if (live) setFailed(true);
      }
    })();
    return () => { live = false; if (url) URL.revokeObjectURL(url); };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- redraw only when the photo or the box changes
  }, [attemptId, boxKey]);

  if (failed) return null;
  return (
    <figure className="overflow-hidden rounded-3xl bg-card ring-1 ring-line">
      <figcaption className="px-5 pt-4 text-lg font-semibold">
        Look here{mark.kind === "exact" && mark.token ? <> — I circled <span className="rounded bg-wrong-bg px-1.5 text-wrong">{mark.token}</span></> : null}
      </figcaption>
      <canvas ref={canvas} className="mt-3 block w-full" aria-label="Your page with the spot to check circled in red" />
    </figure>
  );
}
