import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

/**
 * Convert a still notebook photo (JPEG/PNG/WebP) into a short looping Y4M video file
 * that headless Google Chrome plays as a live webcam stream via `--use-file-for-fake-video-capture`.
 * Fits height within `maxHeight` (default 1080) while preserving exact aspect ratio and even dims,
 * because Chromium's fake capture device crops frames taller than 1080 px when getUserMedia asks
 * for `height: { ideal: 1080 }`.
 */
export function imageToY4m(imagePath, outY4mPath, { fps = 5, seconds = 2, maxHeight = 1080 } = {}) {
  if (!fs.existsSync(imagePath)) {
    throw new Error(`Fake-camera source photo not found: ${imagePath}`);
  }
  fs.mkdirSync(path.dirname(outY4mPath), { recursive: true });
  const vf = `scale='if(gt(ih,${maxHeight}),-2,iw)':'if(gt(ih,${maxHeight}),${maxHeight},ih)',scale=trunc(iw/2)*2:trunc(ih/2)*2`;
  execFileSync(
    "ffmpeg",
    [
      "-y",
      "-loglevel",
      "error",
      "-loop",
      "1",
      "-i",
      imagePath,
      "-t",
      String(seconds),
      "-r",
      String(fps),
      "-vf",
      vf,
      "-pix_fmt",
      "yuv420p",
      "-f",
      "yuv4mpegpipe",
      outY4mPath,
    ],
    { stdio: "pipe" },
  );
  return outY4mPath;
}

/**
 * Chrome launch options for headless real-camera simulation with a static notebook photo.
 */
export function fakeCameraLaunchArgs(y4mPath) {
  return [
    "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream",
    `--use-file-for-fake-video-capture=${y4mPath}`,
  ];
}
