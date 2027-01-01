# DrishtiV2 Headless Chrome E2E Proof Harness

Runs real end-to-end checks against a running DrishtiV2 server using headless Google Chrome (`channel: "chrome"`) and `ffmpeg` fake-webcam streams fed from real handwritten notebook photos.

## Requirements

- Google Chrome (`/usr/bin/google-chrome`) and `ffmpeg` installed.
- DrishtiV2 frontend on `http://127.0.0.1:3000` and backend on `http://127.0.0.1:8000` (override with `DRISHTI_BASE_URL` and `DRISHTI_API_URL`).

## Run

```bash
cd e2e
npm install
npm run proof
```

Output is written to `e2e/output/` (gitignored):
- `e2e/output/drishti-proof.html` — self-contained HTML proof report with embedded screenshots and live telemetry.
- `e2e/output/results.json` — raw check and attempt metrics.
- `e2e/output/shots/*.png` — individual screenshots captured at each step.

## Custom photos

Override the three default photos via environment variables:
- `DRISHTI_PHOTO_MATH_CLEAN`
- `DRISHTI_PHOTO_MATH_MULTI`
- `DRISHTI_PHOTO_ENGLISH`
