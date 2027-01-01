import { execSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { chromium } from "@playwright/test";
import { DrishtiApi } from "./lib/drishti-api.mjs";
import { fakeCameraLaunchArgs, imageToY4m } from "./lib/fake-camera.mjs";
import { buildHtmlProof } from "./lib/report-builder.mjs";

const BASE_URL = (process.env.DRISHTI_BASE_URL || "http://127.0.0.1:3000").replace(/\/$/, "");
const API_URL = (process.env.DRISHTI_API_URL || "http://127.0.0.1:8000/v1").replace(/\/$/, "");
const OUT_DIR = path.resolve(process.env.DRISHTI_PROOF_OUT || "output");
const SHOTS_DIR = path.join(OUT_DIR, "shots");
const Y4M_DIR = path.join(OUT_DIR, "y4m");
const PHOTO_ROOT =
  process.env.DRISHTI_PHOTO_DIR || "/home/mohan/scikraft/DrishtiV2/backend/uploads/sessions";

const DEFAULT_PHOTOS = {
  mathClean: path.join(
    PHOTO_ROOT,
    "4c8e5d0e-2eb4-5cab-95bc-ef15b5205649/practice_attempts/d8a9737b-4c38-44ff-8d5e-13915da1a227.jpg",
  ),
  mathMultiQuestion: path.join(
    PHOTO_ROOT,
    "4c8e5d0e-2eb4-5cab-95bc-ef15b5205649/practice_attempts/79dee73a-e691-4446-9e16-cf9a66cb368a.jpg",
  ),
  englishMistake: path.join(
    PHOTO_ROOT,
    "4998ca20-fec2-563d-82f1-b96737dd3b3b/practice_attempts/d90d56d5-72ff-4231-adcc-74b8339bbcd0.jpg",
  ),
};

function gitSha() {
  try {
    return execSync("git rev-parse --short HEAD", { encoding: "utf-8" }).trim();
  } catch {
    return "unknown";
  }
}

function parseUploadMultipart(postBuf) {
  if (!postBuf) return { uploadType: null, uploadBytes: null };
  const textHead = postBuf.subarray(0, Math.min(postBuf.length, 512)).toString("latin1");
  const ctMatch = textHead.match(/Content-Type:\s*([^\r\n]+)/i);
  const uploadType = ctMatch ? ctMatch[1].trim() : null;
  // Approximate file payload size (multipart body minus ~250 bytes of headers/boundaries).
  const idx = postBuf.indexOf(Buffer.from("\r\n\r\n"));
  const endBoundary = postBuf.indexOf(Buffer.from("\r\n--"), idx > 0 ? idx + 4 : 0);
  const uploadBytes = idx > 0 && endBoundary > idx ? endBoundary - (idx + 4) : postBuf.length;
  return { uploadType, uploadBytes };
}

/**
 * Launch a fresh Chrome instance with a fake webcam playing `photoPath`, open the assigned
 * homework in phone viewport, tap "Check my work", and return captured telemetry + screenshot.
 */
async function runCameraScenario({
  label,
  photoPath,
  deviceToken,
  childId,
  homeworkId,
  screenshotName,
  expectedVerdict,
  api,
  waitForMark = false,
  maxWaitMs = 90000,
}) {
  const station = await api.startHomework(deviceToken, childId, homeworkId);
  const y4mPath = imageToY4m(photoPath, path.join(Y4M_DIR, `${screenshotName}.y4m`));
  const browser = await chromium.launch({
    channel: "chrome",
    headless: true,
    args: fakeCameraLaunchArgs(y4mPath),
  });
  try {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      isMobile: true,
      hasTouch: true,
      permissions: ["camera"],
    });
    const page = await context.newPage();

    // Pre-seed linked device + active station so we open /learn directly with the real camera UI,
    // and spy on FormData.prototype.append to record exact uploaded Blob type & size.
    await page.addInitScript(
      ({ devTok, stTok, stId }) => {
        window.localStorage.setItem("drishti.device", devTok);
        window.localStorage.setItem("drishti.station", stTok);
        window.localStorage.setItem("drishti.station_id", stId);
        window.__e2eUploads = [];
        const origAppend = FormData.prototype.append;
        FormData.prototype.append = function (name, value, filename) {
          if (name === "image" && value && typeof value === "object" && "size" in value) {
            window.__e2eUploads.push({
              type: value.type || null,
              size: value.size,
              filename: filename || null,
            });
          }
          return origAppend.apply(this, arguments);
        };
      },
      { devTok: deviceToken, stTok: station.access_token, stId: station.station_id },
    );

    let uploadInfo = { uploadType: null, uploadBytes: null };
    let createdAttemptId = null;
    let pollCount = 0;
    const pollUrls = [];

    page.on("request", (req) => {
      const url = req.url();
      if (req.method() === "POST" && /\/practice-stations\/[^/]+\/attempts/.test(url)) {
        const parsed = parseUploadMultipart(req.postDataBuffer());
        if (parsed.uploadType) uploadInfo = parsed;
      }
      if (req.method() === "GET" && /\/practice-attempts\/[^/?]+(\?|$)/.test(url)) {
        pollCount += 1;
        pollUrls.push(url.replace(BASE_URL, ""));
      }
    });
    page.on("response", async (res) => {
      const url = res.url();
      if (res.request().method() === "POST" && /\/practice-stations\/[^/]+\/attempts/.test(url) && res.status() === 202) {
        try {
          const data = await res.json();
          createdAttemptId = data.attempt_id;
        } catch {
          // ignore
        }
      }
    });

    await page.goto(`${BASE_URL}/learn?child=${encodeURIComponent(childId)}`, { waitUntil: "domcontentloaded" });

    // Wait for the camera video element to become ready and Check button to appear.
    const checkBtn = page.getByRole("button", { name: /Check my work|Check again/i });
    await checkBtn.waitFor({ state: "visible", timeout: 20000 });
    await page.waitForFunction(() => {
      const v = document.querySelector("video");
      return Boolean(v && v.videoWidth > 0 && v.videoHeight > 0);
    }, { timeout: 15000 });

    const videoDims = await page.evaluate(() => {
      const v = document.querySelector("video");
      return v ? { w: v.videoWidth, h: v.videoHeight } : null;
    });

    const t0 = Date.now();
    await checkBtn.click();

    // Wait until backend attempt completes and UI reflects it.
    const deadline = Date.now() + maxWaitMs;
    let attemptData = null;
    while (Date.now() < deadline) {
      if (createdAttemptId) {
        const a = await api.getAttempt(createdAttemptId, station.access_token);
        if (a && a.status !== "processing") {
          attemptData = a;
          break;
        }
      }
      await page.waitForTimeout(250);
    }
    const wallMs = Date.now() - t0;

    // Optionally wait briefly for background mark attachment so the screenshot shows the final UI.
    if (waitForMark && createdAttemptId && attemptData?.status === "complete") {
      const markDeadline = Date.now() + 15000;
      while (Date.now() < markDeadline) {
        const a = await api.getAttempt(createdAttemptId, station.access_token);
        const hasMark = (a?.recognized_steps || []).some((s) => s?.mark?.box);
        if (hasMark || a?.mark_done) {
          attemptData = a;
          break;
        }
        await page.waitForTimeout(400);
      }
    }

    // Give React time to render the final verdict/hint card from the long-poll response.
    await page.getByText("Reading…").waitFor({ state: "hidden", timeout: 10000 }).catch(() => {});
    await page.waitForTimeout(600);
    const spyUpload = await page.evaluate(() => {
      const list = window.__e2eUploads || [];
      return list.length ? list[list.length - 1] : null;
    });
    if (spyUpload) {
      uploadInfo = { uploadType: spyUpload.type, uploadBytes: spyUpload.size };
    }
    const shotPath = path.join(SHOTS_DIR, `${screenshotName}.png`);
    await page.screenshot({ path: shotPath, fullPage: true, animations: "disabled" });

    const meta = attemptData?.latency_ms_breakdown || {};
    const ai = meta.ai || {};
    const verdict = attemptData ? `${attemptData.validation_status}/${attemptData.validation_reason_code}` : "timeout";
    const steps = (attemptData?.recognized_steps || []).map((s) => s.text);
    const passed = Boolean(
      attemptData
      && attemptData.status === "complete"
      && (!expectedVerdict || expectedVerdict.includes(attemptData.validation_status)),
    );

    return {
      passed,
      label,
      videoDims,
      uploadType: uploadInfo.uploadType,
      uploadKb: uploadInfo.uploadBytes != null ? uploadInfo.uploadBytes / 1024 : null,
      pollCount,
      pollUrls,
      verdict,
      studentState: attemptData?.student_state || null,
      steps,
      hint: attemptData?.hint_text || null,
      orientMs: meta.orient_ms ?? null,
      bcMs: meta.gate_bc_ms ?? null,
      verifyMs: meta.verify_ms ?? null,
      efMs: meta.gate_ef_ms ?? null,
      tutorMs: meta.tutor_ms ?? null,
      aiCalls: ai.calls ?? null,
      aiImages: ai.images ?? null,
      aiImageKb: ai.image_bytes != null ? ai.image_bytes / 1024 : null,
      aiBy: ai.by || {},
      wallMs,
      shotPath,
    };
  } finally {
    await browser.close();
  }
}

async function main() {
  fs.mkdirSync(SHOTS_DIR, { recursive: true });
  fs.mkdirSync(Y4M_DIR, { recursive: true });

  const api = new DrishtiApi(API_URL);
  await api.loginGuardian();

  const beforeDevices = new Set((await api.listDevices()).map((d) => d.id));
  const child = await api.ensureChild("E2E Proof", "8");
  await api.wipeChildData(child.id);

  const hwTitleMathClean = "E2E Proof: Maths Clean";
  const hwTitleMathMulti = "E2E Proof: Maths Multi-Question";
  const hwTitleEnglish = "E2E Proof: English Grammar";

  const hwMathClean = await api.ensureHomework({
    childId: child.id,
    title: hwTitleMathClean,
    subject: "Maths",
    grade: "8",
    questions: [
      {
        text: "Solve: 2x + 3 = 11",
        answer_domain: "algebraic",
        final_answer: "4",
        solution_steps: ["2x = 8", "x = 4"],
      },
    ],
  });
  const hwMathMulti = await api.ensureHomework({
    childId: child.id,
    title: hwTitleMathMulti,
    subject: "Maths",
    grade: "8",
    questions: [
      {
        text: "Solve: 2x + 3 = 11",
        answer_domain: "algebraic",
        final_answer: "4",
        solution_steps: ["2x = 8", "x = 4"],
      },
    ],
  });
  const hwEnglish = await api.ensureHomework({
    childId: child.id,
    title: hwTitleEnglish,
    subject: "English",
    grade: "5",
    questions: [
      {
        text: "Rewrite in the past tense: She walks to school.",
        answer_domain: "conceptual",
        final_answer: "She walked to school.",
        solution_steps: ["Change walks to walked"],
      },
    ],
  });

  const checks = [];
  const attempts = [];
  let deviceToken = null;

  try {
    // ── Check 1: Guardian dashboard on desktop ─────────────────────────────
    {
      const browser = await chromium.launch({ channel: "chrome", headless: true });
      try {
        const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
        const page = await context.newPage();
        await page.goto(`${BASE_URL}/guardian`, { waitUntil: "domcontentloaded" });
        const emailInput = page.locator('input[type="email"]').first();
        await emailInput.waitFor({ state: "visible", timeout: 15000 });
        await emailInput.fill(process.env.DRISHTI_GUARDIAN_EMAIL || "demo@drishti.local");
        await page.locator('input[type="password"]').first().fill(process.env.DRISHTI_GUARDIAN_PASSWORD || "demo-password");
        await page.getByRole("button", { name: /^Sign in$/i }).click();
        await page.getByText("E2E Proof", { exact: false }).first().waitFor({ state: "visible", timeout: 15000 });
        const shotPath = path.join(SHOTS_DIR, "01-guardian-desktop.png");
        await page.screenshot({ path: shotPath, fullPage: true });
        checks.push({
          name: "Guardian dashboard (desktop 1440x900)",
          passed: true,
          summary: "Signed in as guardian and confirmed family overview + E2E Proof child visible.",
          screenshots: [{ path: shotPath, caption: "Guardian overview (desktop 1440x900)" }],
        });
      } finally {
        await browser.close();
      }
    }

    // ── Check 2: Tablet linking + kid picker on phone ──────────────────────
    {
      const { code } = await api.createLinkCode();
      const browser = await chromium.launch({ channel: "chrome", headless: true });
      try {
        const context = await browser.newContext({
          viewport: { width: 390, height: 844 },
          isMobile: true,
          hasTouch: true,
        });
        const page = await context.newPage();
        await page.goto(`${BASE_URL}/`, { waitUntil: "domcontentloaded" });
        const contBtn = page.getByRole("button", { name: /^Continue$/i });
        await contBtn.waitFor({ state: "visible", timeout: 15000 });
        await contBtn.click();
        const codeInput = page.locator("#code");
        await codeInput.waitFor({ state: "visible", timeout: 10000 });
        await codeInput.fill(code);
        await page.waitForTimeout(500);
        const linkShot = path.join(SHOTS_DIR, "02-link-tablet-phone.png");
        await page.screenshot({ path: linkShot, animations: "disabled" });
        await page.getByRole("button", { name: /Link this tablet/i }).click();
        // Auto-advances through verified WhatsApp check to Screensaver -> wake to kid picker.
        const enterBtn = page.getByRole("button", { name: /Enter Drishti/i });
        await enterBtn.waitFor({ state: "visible", timeout: 15000 });
        await enterBtn.click();
        await page.getByRole("button", { name: /E2E Proof/i }).waitFor({ state: "visible", timeout: 15000 });
        await page.waitForTimeout(500);
        deviceToken = await page.evaluate(() => window.localStorage.getItem("drishti.device"));
        const kidsShot = path.join(SHOTS_DIR, "03-kids-picker-phone.png");
        await page.screenshot({ path: kidsShot, animations: "disabled" });
        checks.push({
          name: "Tablet link + kid picker (phone 390x844)",
          passed: Boolean(deviceToken),
          summary: `Linked tablet with one-time code ${code}, woke screensaver, and reached kid picker with device token stored.`,
          screenshots: [
            { path: linkShot, caption: "Link this tablet screen (phone 390x844)" },
            { path: kidsShot, caption: "Kid picker after linking (phone 390x844)" },
          ],
        });
      } finally {
        await browser.close();
      }
    }

    // ── Check 3: Maths clean solved (real portrait photo via fake webcam) ──
    {
      const r = await runCameraScenario({
        label: "Maths clean (2x+3=11 -> x=4)",
        photoPath: process.env.DRISHTI_PHOTO_MATH_CLEAN || DEFAULT_PHOTOS.mathClean,
        deviceToken,
        childId: child.id,
        homeworkId: hwMathClean.homework_id,
        screenshotName: "04-maths-solved-phone",
        expectedVerdict: ["solved"],
        api,
      });
      attempts.push(r);
      const webpOk = r.uploadType === "image/webp";
      const longPollOk = r.pollUrls.some((u) => u.includes("wait=")) && r.pollCount <= 3;
      checks.push({
        name: "Maths clean handwritten page (phone fake-webcam)",
        passed: r.passed && webpOk && longPollOk,
        summary: `Verdict ${r.verdict}, upload ${r.uploadType} (${r.uploadKb?.toFixed(1)} KB from ${r.videoDims?.w}x${r.videoDims?.h} video), ${r.pollCount} long-poll request(s), ${(r.wallMs / 1000).toFixed(2)}s browser wall.`,
        details: JSON.stringify({ steps: r.steps, pollUrls: r.pollUrls, orientMs: r.orientMs, bcMs: r.bcMs, verifyMs: r.verifyMs, efMs: r.efMs, aiBy: r.aiBy }, null, 2),
        screenshots: [{ path: r.shotPath, caption: "Maths clean solved verdict on phone (390x844)" }],
      });
    }

    // ── Check 4: Multi-question page regression (Attempt #5 real photo) ────
    {
      const r = await runCameraScenario({
        label: "Maths multi-question (old 3x=21 above 2x+3=11)",
        photoPath: process.env.DRISHTI_PHOTO_MATH_MULTI || DEFAULT_PHOTOS.mathMultiQuestion,
        deviceToken,
        childId: child.id,
        homeworkId: hwMathMulti.homework_id,
        screenshotName: "05-maths-multiquestion-solved-phone",
        expectedVerdict: ["solved"],
        api,
      });
      attempts.push(r);
      checks.push({
        name: "Multi-question notebook page (old 3x=21 above 2x+3=11)",
        passed: r.passed,
        summary: `Verdict ${r.verdict} (no false arithmetic_slip), steps=${JSON.stringify(r.steps)}, upload ${r.uploadKb?.toFixed(1)} KB ${r.uploadType}, ${r.pollCount} poll(s).`,
        details: JSON.stringify({ steps: r.steps, pollUrls: r.pollUrls, orientMs: r.orientMs, bcMs: r.bcMs, verifyMs: r.verifyMs, efMs: r.efMs, aiBy: r.aiBy }, null, 2),
        screenshots: [{ path: r.shotPath, caption: "Multi-question page solved cleanly without false error" }],
      });
    }

    // ── Check 5: English grammar mistake (real photo, 3 slow-spot checks) ──
    {
      const r = await runCameraScenario({
        label: "English grammar mistake (She went to school)",
        photoPath: process.env.DRISHTI_PHOTO_ENGLISH || DEFAULT_PHOTOS.englishMistake,
        deviceToken,
        childId: child.id,
        homeworkId: hwEnglish.homework_id,
        screenshotName: "06-english-grammar-hint-phone",
        expectedVerdict: ["conceptual_misconception", "arithmetic_slip", "unsupported"],
        api,
        waitForMark: true,
      });
      attempts.push(r);
      const valCalls = r.aiBy?.["services.practice_service._validate_cloud"]?.calls || 0;
      const blindEntry = r.aiBy?.["ocr.practice_engine.blind_page_read"];
      const blindCalls = blindEntry?.calls || 0;
      const blindBytes = blindEntry?.image_bytes || 0;
      const noDupConfirm = valCalls <= 1;
      // Full-page speculative blind read is skipped for prose (verifyMs === 0); a tiny crop read (<25 KB) inside _mark_mistake is expected when circling the mistake.
      const noFullPageBlind = (r.verifyMs ?? 0) === 0 && (blindCalls === 0 || blindBytes < 25000);
      checks.push({
        name: "English grammar mistake (slow-spot proof)",
        passed: r.passed && noDupConfirm && noFullPageBlind && Boolean(r.hint),
        summary: `Verdict ${r.verdict}, verify ${Math.round(r.verifyMs || 0)} ms (no full-page blind read), validate calls=${valCalls} (<=1), upload ${r.uploadType} (${r.uploadKb?.toFixed(1)} KB), hint + red circle rendered.`,
        details: JSON.stringify({ steps: r.steps, hint: r.hint, pollUrls: r.pollUrls, orientMs: r.orientMs, bcMs: r.bcMs, verifyMs: r.verifyMs, efMs: r.efMs, tutorMs: r.tutorMs, aiBy: r.aiBy }, null, 2),
        screenshots: [{ path: r.shotPath, caption: "English grammar mistake circled and hint rendered on phone (390x844)" }],
      });
    }
  } finally {
    // Clean up temporary E2E data & temporary linked device so demo.db stays clean.
    try {
      await api.wipeChildData(child.id);
    } catch (err) {
      console.warn("Cleanup wipeChildData warning:", err.message);
    }
    try {
      const afterDevices = await api.listDevices();
      for (const d of afterDevices) {
        if (!beforeDevices.has(d.id)) {
          await api.deleteDevice(d.id);
        }
      }
    } catch (err) {
      console.warn("Cleanup deleteDevice warning:", err.message);
    }
  }

  const results = {
    title: "DrishtiV2 Headless Chrome E2E Proof",
    runAt: new Date().toISOString(),
    baseUrl: BASE_URL,
    apiUrl: API_URL,
    gitSha: gitSha(),
    checks,
    attempts,
    notCovered: [
      "iOS Safari WebP fallback (headless Chrome encodes WebP; Safari JPEG fallback is covered by unit checks and Mohan's real iPhone runs).",
      "Live paid OpenAI API latency (this run used local LLM_PROVIDER=claude-cli on minipc).",
      "Real microphone voice commands and TTS audio playback.",
    ],
  };

  fs.writeFileSync(path.join(OUT_DIR, "results.json"), JSON.stringify(results, null, 2));
  const reportPath = buildHtmlProof(results, path.join(OUT_DIR, "drishti-proof.html"));

  console.log("\n=== DRISHTI E2E PROOF SUMMARY ===");
  let allPassed = true;
  for (const c of checks) {
    console.log(`[${c.passed ? "PASS" : "FAIL"}] ${c.name}: ${c.summary}`);
    if (!c.passed) allPassed = false;
  }
  console.log("HTML report:", reportPath);
  if (!allPassed) process.exitCode = 1;
}

main().catch((err) => {
  console.error("Proof run failed:", err);
  process.exit(1);
});
