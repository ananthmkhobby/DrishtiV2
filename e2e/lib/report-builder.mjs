import fs from "node:fs";
import path from "node:path";

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function imgTag(shotPath, alt) {
  if (!shotPath || !fs.existsSync(shotPath)) {
    return `<p class="missing">Missing screenshot: ${esc(shotPath)}</p>`;
  }
  const b64 = fs.readFileSync(shotPath).toString("base64");
  return `<figure><img alt="${esc(alt)}" src="data:image/png;base64,${b64}"><figcaption>${esc(alt)}</figcaption></figure>`;
}

export function buildHtmlProof(results, outHtmlPath) {
  const rows = (results.checks || [])
    .map((c) => {
      const badge = c.passed
        ? `<span class="badge pass">PASS</span>`
        : `<span class="badge fail">FAIL</span>`;
      return `<tr><td>${esc(c.name)}</td><td>${badge}</td><td>${esc(c.summary)}</td></tr>`;
    })
    .join("\n");

  const metricRows = (results.attempts || [])
    .map((a) => {
      const byCalls = Object.entries(a.aiBy || {})
        .map(([k, v]) => `${k.split(".").pop()} x${v.calls} (${Math.round(v.ms || 0)}ms)`)
        .join(", ");
      return `<tr>
        <td>${esc(a.label)}</td>
        <td>${esc(a.uploadType || "-")}</td>
        <td>${a.uploadKb != null ? `${a.uploadKb.toFixed(1)} KB` : "-"}</td>
        <td>${esc(a.pollCount ?? "-")}</td>
        <td>${esc(a.verdict || "-")}</td>
        <td>${a.orientMs != null ? `${Math.round(a.orientMs)} ms` : "-"}</td>
        <td>${a.bcMs != null ? `${Math.round(a.bcMs)} ms` : "-"}</td>
        <td>${a.verifyMs != null ? `${Math.round(a.verifyMs)} ms` : "-"}</td>
        <td>${a.efMs != null ? `${Math.round(a.efMs)} ms` : "-"}</td>
        <td>${a.wallMs != null ? `${(a.wallMs / 1000).toFixed(2)} s` : "-"}</td>
        <td>${esc(a.aiCalls ?? "-")} <span class="muted">${esc(byCalls)}</span></td>
      </tr>`;
    })
    .join("\n");

  const sections = (results.checks || [])
    .map((c, idx) => {
      const shots = (c.screenshots || [])
        .map((s) => imgTag(s.path, s.caption))
        .join("\n");
      const details = c.details ? `<pre>${esc(c.details)}</pre>` : "";
      return `<section>
        <h2>${idx + 1}. ${esc(c.name)}</h2>
        <p>${esc(c.summary)}</p>
        ${details}
        <div class="shots">${shots}</div>
      </section>`;
    })
    .join("\n");

  const notCovered = (results.notCovered || [])
    .map((n) => `<li>${esc(n)}</li>`)
    .join("\n");

  const html = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(results.title || "DrishtiV2 E2E Proof")}</title>
<style>
  body { font: 15px/1.55 system-ui, -apple-system, sans-serif; max-width: 1080px; margin: 28px auto; padding: 0 18px; color: #1a1a1a; background: #fff; }
  h1 { font-size: 24px; margin-bottom: 4px; }
  h2 { font-size: 18px; margin-top: 28px; border-bottom: 1px solid #e5e7eb; padding-bottom: 4px; }
  .meta { color: #555; font-size: 13px; margin-bottom: 18px; }
  table { width: 100%; border-collapse: collapse; margin: 12px 0 20px; font-size: 13.5px; }
  th, td { text-align: left; padding: 7px 10px; border-bottom: 1px solid #e5e7eb; vertical-align: top; }
  th { background: #f8fafc; font-weight: 600; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }
  .pass { background: #dcfce7; color: #166534; }
  .fail { background: #fee2e2; color: #991b1b; }
  .muted { color: #64748b; font-size: 12px; display: block; }
  .shots { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; margin-top: 10px; }
  figure { margin: 0; border: 1px solid #d1d5db; border-radius: 8px; padding: 8px; background: #fafafa; }
  figure img { width: 100%; height: auto; display: block; border-radius: 4px; }
  figcaption { font-size: 12.5px; color: #475569; margin-top: 6px; }
  pre { background: #f4f4f5; padding: 10px 12px; border-radius: 6px; overflow-x: auto; font-size: 12.5px; }
  .missing { color: #991b1b; font-weight: 600; }
</style>
</head>
<body>
  <h1>${esc(results.title || "DrishtiV2 E2E Proof")}</h1>
  <div class="meta">
    Run at ${esc(results.runAt)} · App ${esc(results.baseUrl)} · Commit ${esc(results.gitSha || "unknown")}
  </div>

  <h2>Summary</h2>
  <table>
    <thead><tr><th>Check</th><th>Result</th><th>Details</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>

  <h2>Live capture network and latency telemetry</h2>
  <table>
    <thead>
      <tr>
        <th>Scenario</th><th>Upload type</th><th>Upload size</th><th>Polls</th>
        <th>Verdict</th><th>Orient</th><th>Read</th><th>Verify</th><th>Grade</th>
        <th>Browser wall</th><th>LLM calls</th>
      </tr>
    </thead>
    <tbody>${metricRows}</tbody>
  </table>

  ${sections}

  <h2>Not covered</h2>
  <ul>${notCovered}</ul>
</body>
</html>`;

  fs.mkdirSync(path.dirname(outHtmlPath), { recursive: true });
  fs.writeFileSync(outHtmlPath, html, "utf-8");
  return outHtmlPath;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const input = process.argv[2] || path.resolve("output/results.json");
  const output = process.argv[3] || path.resolve("output/drishti-proof.html");
  const data = JSON.parse(fs.readFileSync(input, "utf-8"));
  buildHtmlProof(data, output);
  console.log("Wrote HTML proof report:", output);
}
