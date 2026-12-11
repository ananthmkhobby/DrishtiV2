/**
 * Demo-only camera stand-in: a canvas "notebook page" on which a child's working appears line
 * by line, then starts over. Lets the whole loop be tried on a machine with no webcam.
 */
const LINES = ["my working:", "first I read it again", "then I try the method", "so my answer is here"];
const STEP_MS = 4500;

export function sampleNotebookStream(): MediaStream {
  const canvas = document.createElement("canvas");
  canvas.width = 1280;
  canvas.height = 720;
  const ctx = canvas.getContext("2d")!;
  const t0 = Date.now();

  const draw = () => {
    const shown = Math.min(LINES.length, 1 + Math.floor(((Date.now() - t0) % (STEP_MS * (LINES.length + 2))) / STEP_MS));
    ctx.fillStyle = "#fbf9f2";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.strokeStyle = "#b9c7e6";
    ctx.lineWidth = 2;
    for (let y = 120; y < canvas.height; y += 80) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(canvas.width, y);
      ctx.stroke();
    }
    ctx.strokeStyle = "#e7a3a3";
    ctx.beginPath();
    ctx.moveTo(110, 0);
    ctx.lineTo(110, canvas.height);
    ctx.stroke();
    ctx.fillStyle = "#26356b";
    ctx.font = "italic 54px 'Comic Sans MS', 'Segoe Print', cursive";
    LINES.slice(0, shown).forEach((l, i) => ctx.fillText(l, 150, 105 + i * 80 + (i % 2) * 2));
  };
  draw();
  setInterval(draw, 400);
  return canvas.captureStream(5);
}
