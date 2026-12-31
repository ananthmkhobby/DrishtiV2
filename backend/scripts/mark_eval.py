"""
Try the circle-the-mistake pipeline on a set of real photos and save pictures to look at.

  .venv/bin/python scripts/mark_eval.py manifest.json out_dir

manifest.json is a list of {"photo": path, "steps": ["3 + 13", "= 26"], "index": 0, "wrong": "what is wrong, plain words"}.
Photos of children stay OUT of the repository: keep the manifest and the output beside them, not in git.
For each photo it prints the upright turn it chose, whether the line box was found and verified, and the circle, and writes
<out_dir>/<n>.jpg with the line box in green and the circle in red.
"""
import asyncio
import json
import sys
from pathlib import Path

import cv2

from app.config import get_settings
from app.ocr import error_mark, practice_engine as pe
from app.services import practice_service as ps


async def one(i: int, item: dict, out: Path, key: str, model: str) -> None:
    img = cv2.imread(item["photo"])
    if img is None:
        print(i, "cannot open", item["photo"])
        return
    steps = [{"text": t} for t in item["steps"]]
    idx = item.get("index", 0)
    img = await pe.straighten(img, item["steps"], key, model)
    turn = "straightened"
    line = await ps._ground_step(img, steps, idx, key, model)
    mark = await error_mark.pinpoint(img, line, steps[idx]["text"], item.get("wrong", "this step is wrong"), key, model) if line else None
    h, w = img.shape[:2]
    for box, colour in ((line, (0, 160, 0)), ((mark or {}).get("box"), (0, 0, 230))):
        if box:
            cv2.rectangle(img, (int(box[0] * w / 1000), int(box[1] * h / 1000)), (int(box[2] * w / 1000), int(box[3] * h / 1000)), colour, 4)
    cv2.imwrite(str(out / f"{i}.jpg"), cv2.resize(img, (w // 2, h // 2)) if max(h, w) > 1200 else img)
    print(i, Path(item["photo"]).name[:10], "turn", turn, "| line", "found" if line else "NOT found", "| circle", (mark or {}).get("kind", "none"), (mark or {}).get("token", ""))


async def main() -> None:
    items = json.load(open(sys.argv[1]))
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    st = get_settings()
    for i, item in enumerate(items):
        await one(i, item, out, st.openai_api_key, st.practice_vision_model)


if __name__ == "__main__":
    asyncio.run(main())
