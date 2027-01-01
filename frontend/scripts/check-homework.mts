import assert from "node:assert/strict";
import test from "node:test";
import { NotebookReader } from "../src/lib/notebook.ts";
import type { PageScan } from "../src/lib/api.ts";

function scan(text: string, conf = 0.95): PageScan {
  return {
    engine: "offline", rotation: 0, ai_calls: 0, page_fallback: false,
    lines: text.split("\n").map(text => ({
      text, conf, source: "offline", unclear: false, offline_text: null, reasons: [],
    })),
  };
}

const still = new Uint8Array(5000);
const moved = still.slice().fill(150, 0, 300);

test("motion resets both the settling timer and a pending read", () => {
  const reader = new NotebookReader();
  assert.equal(reader.ready(still, 0), false);
  assert.equal(reader.ready(still, 1000), false);
  assert.equal(reader.ready(still, 1200), true);
  assert.equal(reader.read(scan("9 × 5 = 45"), 1200).status, "confirming");
  assert.equal(reader.ready(still, 1600), false);
  assert.equal(reader.ready(moved, 2000), false);
  assert.equal(reader.ready(moved, 3200), true);
  assert.equal(reader.read(scan("9 × 5 = 45"), 3200).status, "confirming");
  assert.equal(reader.ready(moved, 4000), true);
  assert.equal(reader.read(scan("9x5=45"), 4000).status, "grade");
});

test("a changed answer needs two fresh readings", () => {
  const reader = new NotebookReader();
  assert.equal(reader.read(scan("4"), 0).status, "confirming");
  assert.equal(reader.read(scan("45"), 800).status, "confirming");
  assert.equal(reader.read(scan("45"), 1600).status, "grade");
});

test("failed or ambiguous scans break confirmation and throttle retries", () => {
  for (const invalid of [null, scan(""), scan("45", 0.5), scan("4 5"), scan("9 x 5 ="),
    scan("44\n45"), scan("3=4=5"), scan("45 or 46")]) {
    const reader = new NotebookReader();
    reader.ready(still, 0);
    reader.read(scan("45"), 1200);
    assert.equal(reader.read(invalid, 2000).status, "unclear");
    assert.equal(reader.ready(still, 2200), false);
    assert.equal(reader.read(scan("45"), 5600).status, "confirming");
  }
});

test("holding an answer still or moving it around cannot resubmit it", () => {
  const reader = new NotebookReader();
  reader.ready(still, 0);
  reader.read(scan("46"), 1200);
  assert.equal(reader.read(scan("46"), 2000).status, "grade");
  reader.markChecked("46");
  assert.equal(reader.ready(still, 10000), false);
  assert.equal(reader.ready(moved, 11000), false);
  assert.equal(reader.ready(moved, 12200), true);
  assert.equal(reader.read(scan("9 x 5=46"), 12200).status, "repeat");
  const edit = moved.slice().fill(200, 500, 520);
  assert.equal(reader.ready(edit, 12800), false);
  assert.equal(reader.ready(edit, 14000), true);
  assert.equal(reader.read(scan("45"), 14000).status, "confirming");
  assert.equal(reader.read(scan("45"), 14800).status, "grade");
});

test("the last bare answer is ignored after Next, but a new equation can use it", () => {
  const reader = new NotebookReader();
  assert.equal(reader.read(scan("45"), 0, "45").status, "previous");
  assert.equal(reader.read(scan("45"), 4000, "45").status, "previous");
  assert.equal(reader.read(scan("5 x 9 = 45"), 8000, "45").status, "confirming");
  assert.equal(reader.read(scan("5 x 9 = 45"), 8800, "45").status, "grade");
});

test("a correction during the grade request is still scanned", () => {
  const reader = new NotebookReader();
  reader.ready(still, 0);
  reader.read(scan("46"), 1200);
  assert.equal(reader.read(scan("46"), 2000).status, "grade");
  reader.ready(moved, 2400);
  reader.markChecked("46");
  assert.equal(reader.ready(moved, 2800), false);
  assert.equal(reader.ready(moved, 4000), true);
});
