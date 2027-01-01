"""Tests for Real-Phone Bugfixes + Phase 3 (overlapped verification, mark budget) + Phase 4 (long-poll)."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from app import ai_usage, cli_llm_adapter, llm_client
from app.config import Settings
from app.ocr import practice_engine
from app.services import attempt_events, practice_service


def _blank_img(w: int = 800, h: int = 600) -> np.ndarray:
    img = np.full((h, w, 3), 245, dtype=np.uint8)
    cv2.putText(img, "2x + 3 = 11", (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (20, 20, 20), 4)
    cv2.putText(img, "x = 4", (40, 320), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (20, 20, 20), 4)
    return img


# ─── 1. CLI cancel safety + telemetry ───────────────────────────────────────

@pytest.mark.asyncio
async def test_cli_subprocess_killed_and_reaped_on_cancel(monkeypatch):
    state = {"killed": False, "waited": False}

    class FakeProc:
        returncode = None

        async def communicate(self, _data):
            await asyncio.sleep(10)
            return b"", b""

        def kill(self):
            state["killed"] = True
            self.returncode = -9

        async def wait(self):
            state["waited"] = True
            return -9

    async def fake_exec(*_args, **_kwargs):
        return FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    task = asyncio.create_task(
        cli_llm_adapter._run_subprocess(["claude", "-p"], stdin_bytes=b"", cwd="/tmp", env={}, timeout_sec=30)
    )
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert state["killed"] is True
    assert state["waited"] is True


@pytest.mark.asyncio
async def test_cli_telemetry_records_caller_label_images_bytes_and_ms(monkeypatch):
    async def fake_run(cmd, *, stdin_bytes, cwd, env, timeout_sec):
        await asyncio.sleep(0.01)
        out = json.dumps({
            "type": "result",
            "is_error": False,
            "result": '{"ok": true}',
            "usage": {"input_tokens": 50, "output_tokens": 10},
        })
        return 0, out + "\n", ""

    monkeypatch.setattr(cli_llm_adapter, "find_cli_binary", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli_llm_adapter, "_run_subprocess", fake_run)

    tracker = ai_usage.start()
    s = Settings(environment="test", llm_provider="claude-cli")
    client = llm_client.get_chat_client(settings=s)

    async def helper_extract_demo():
        return await client.chat.completions.create(
            model="sonnet",
            response_format={"type": "json_object"},
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": "Read"},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
                ],
            }],
        )

    await helper_extract_demo()
    summary = tracker.summary()
    assert summary["calls"] == 1
    assert summary["images"] == 1
    assert summary["image_bytes"] == 3
    assert summary["ms"] > 0
    labels = list(summary["by"].keys())
    assert any("helper_extract_demo" in lbl for lbl in labels), labels


# ─── 2. Multi-question Gate D guard ─────────────────────────────────────────

def test_gate_d_multi_question_and_correction_cases():
    # Case 1: Attempt #5 real steps — older solved problem above current question.
    attempt5 = [
        "3x = 21", "x = 21/3", "x = 7",
        "2x + 3 = 11", "2x = 11 - 3", "2x = 8", "x = 8/2", "x = 4",
    ]
    r1 = practice_service.run_gate_d(attempt5, None, question_text="Solve: 2x + 3 = 11")
    assert r1 is not None and r1["verdict"] == "arithmetically_valid"
    assert r1["step_index"] == 7

    # Case 2: Older solved assignment without restating the new question.
    r2 = practice_service.run_gate_d(
        ["x = 7", "2x = 11 - 3", "2x = 8", "x = 4"], None, question_text="Solve: 2x + 3 = 11"
    )
    assert r2 is not None and r2["verdict"] == "arithmetically_valid"
    assert r2["step_index"] == 3

    # Case 3: Word problem (no equation in question_text) below an older solved problem.
    r3 = practice_service.run_gate_d(
        ["x = 7", "2x + 5 = 19", "2x = 14", "x = 7"], None, question_text="Twice a number plus five is nineteen."
    )
    assert r3 is not None and r3["verdict"] == "arithmetically_valid"

    # Case 4: Previous capture ended on old problem `x = 7`, new capture is just `2x + 3 = 11`.
    r4 = practice_service.run_gate_d(["2x + 3 = 11"], "x = 7", question_text="Solve: 2x + 3 = 11")
    assert r4 is None

    # Case 5: Child corrected wrong answer `x = 5` (prev capture) to `x = 4` (new capture).
    r5 = practice_service.run_gate_d(["x = 4"], "x = 5", question_text="Solve: 2x + 3 = 11")
    assert r5 is None

    # Case 6: Real mistake AFTER old work MUST still be caught with ABSOLUTE step_index.
    bad_after_old = [
        "3x = 21", "x = 21/3", "x = 7",
        "2x + 3 = 11", "2x = 14", "x = 7",
    ]
    r6 = practice_service.run_gate_d(bad_after_old, None, question_text="Solve: 2x + 3 = 11")
    assert r6 is not None and r6["verdict"] == "arithmetic_error"
    assert r6["step_index"] == 4

    # Case 7: Intermediate fraction `x = 21/3` -> wrong `x = 8` MUST still be caught (21/3 is NOT lowest terms).
    r7 = practice_service.run_gate_d(["3x = 21", "x = 21/3", "x = 8"], None, question_text="Solve: 3x = 21")
    assert r7 is not None and r7["verdict"] == "arithmetic_error"
    assert r7["step_index"] == 2

    # Opus 5.6 Must fix #1: partial equation fragments must NOT match the question equation.
    f1 = practice_service.run_gate_d(["3x + 2x = 10", "2x = 10", "x = 5"], None, question_text="Solve: 3x + 2x = 10")
    assert f1 is not None and f1["verdict"] == "arithmetic_error" and f1["step_index"] == 1

    f2 = practice_service.run_gate_d(
        ["12x + 3 = 27", "2x + 3 = 27", "2x = 24", "x = 12"], None, question_text="Solve: 12x + 3 = 27"
    )
    assert f2 is not None and f2["verdict"] == "arithmetic_error" and f2["step_index"] == 1

    f3 = practice_service.run_gate_d(["5x = 15", "x = 1"], None, question_text="Solve: 5x = 15")
    assert f3 is not None and f3["verdict"] == "arithmetic_error" and f3["step_index"] == 1

    f4 = practice_service.run_gate_d(["x = 1"], "5x = 15", question_text="Solve: 5x = 15")
    assert f4 is not None and f4["verdict"] == "arithmetic_error" and f4["step_index"] == 0

    # Opus 5.6 Should fix #2: multiple roots, solved->solved on one page, and lowest-terms fractions.
    assert practice_service.run_gate_d(["x = 2", "x = 3"], None, question_text="Solve: (x-2)(x-3)=0") is None
    assert practice_service.run_gate_d(["x = 7", "x = 4"], None, question_text="Solve: 2x + 3 = 11") is None
    r_frac = practice_service.run_gate_d(
        ["x = 3/4", "2x = 11 - 3", "x = 4"], None, question_text="Solve: 2x + 3 = 11"
    )
    assert r_frac is not None and r_frac["verdict"] == "arithmetically_valid"
    assert practice_service.run_gate_d(["x = 1/2"], "x = 3/4", question_text="Solve: 2x = 1") is None

    # Opus 5.6 Round 2 Must fix #1: multi-equation questions, verify-solution prompts, and restated equations after a mistake.
    m1 = practice_service.run_gate_d(
        ["3x = 21", "x = 8", "2x + 3 = 11", "2x = 8", "x = 4"], None, question_text="Solve: 3x = 21; 2x + 3 = 11"
    )
    assert m1 is not None and m1["verdict"] == "arithmetic_error" and m1["step_index"] == 1

    m2 = practice_service.run_gate_d(
        ["2x + 3 = 11", "2x = 14", "x = 4"], None, question_text="Verify that x = 4 is a solution of 2x + 3 = 11"
    )
    assert m2 is not None and m2["verdict"] == "arithmetic_error" and m2["step_index"] == 1

    m3 = practice_service.run_gate_d(
        ["2x + 3 = 11", "2x = 14", "2x + 3 = 11"], None, question_text="Solve: 2x + 3 = 11"
    )
    assert m3 is not None and m3["verdict"] == "arithmetic_error" and m3["step_index"] == 1

    # Opus 5.6 Round 2 Nit #5 + Astra: thousands commas and tuple-parsed commas never crash Gate D.
    assert practice_engine._extract_question_equations("Solve: 5x = 1,000") == ["5x=1,000"]
    assert practice_engine._extract_question_equations("Solve: x + 1,500 = 3,000") == ["x+1,500=3,000"]
    assert practice_engine._extract_question_equations("3 + ? = 10") == []
    r_comma = practice_service.run_gate_d(
        ["x=1,000", "2x+3=11", "x=4"], None, question_text="Solve: 2x + 3 = 11"
    )
    assert r_comma is not None and r_comma["verdict"] == "arithmetically_valid"
    assert not practice_engine.is_solved_assignment("x = 2, 3")


# ─── 3. Extraction `"for": "other"` filter + off_topic skip in _retry_turned ─

@pytest.mark.asyncio
async def test_extract_steps_drops_other_question_blocks_and_retry_turned_skips_confident_off_topic(monkeypatch):
    payload = {
        "steps": [
            {"text": "3x = 21", "bbox": [10, 10, 200, 50], "confidence": 96, "for": "other"},
            {"text": "x = 7", "bbox": [10, 60, 150, 100], "confidence": 96, "for": "other"},
            {"text": "2x + 3 = 11", "bbox": [10, 200, 300, 250], "confidence": 97, "for": "this"},
            {"text": "x = 4", "bbox": [10, 260, 150, 310], "confidence": 97},
        ],
        "overall_confidence": 96,
        "empty_reason": "none",
        "diagram_context": None,
    }

    class FakeCompletions:
        async def create(self, **_kw):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    monkeypatch.setattr(llm_client, "get_chat_client", lambda *_a, **_kw: fake_client)
    monkeypatch.setattr(llm_client, "resolve_chat_model", lambda m, **_kw: m)

    ext = await practice_engine.extract_steps(_blank_img(), "Solve: 2x + 3 = 11", api_key="sk-test")
    assert [s["text"] for s in ext["steps"]] == ["2x + 3 = 11", "x = 4"]

    # If ALL steps are tagged "other", extraction becomes off_topic.
    payload["steps"] = payload["steps"][:2]
    ext_other = await practice_engine.extract_steps(_blank_img(), "Solve: 2x + 3 = 11", api_key="sk-test")
    assert ext_other["steps"] == []
    assert ext_other["empty_reason"] == "off_topic"

    # Confident off_topic must skip the 3 serial rotations in _retry_turned.
    called = {"n": 0}

    async def boom_extract(*_a, **_kw):
        called["n"] += 1
        return {"steps": [], "overall_confidence": 0.0, "empty_reason": "illegible"}

    monkeypatch.setattr(practice_engine, "extract_steps", boom_extract)
    s = Settings(environment="test", openai_api_key="sk-test")
    out_ext, _ = await practice_service._retry_turned(_blank_img(), ext_other, "Solve: 2x + 3 = 11", "Math", s)
    assert called["n"] == 0
    assert out_ext["empty_reason"] == "off_topic"


# ─── 4. Overlapped blind read + rotation cache refresh ──────────────────────

@pytest.mark.asyncio
async def test_verify_steps_consumes_overlapped_blind_task_and_reuses_blind_lines(monkeypatch):
    calls = {"blind": 0}

    async def fake_blind(_img, _key, _model="gpt-4o", **_kw):
        calls["blind"] += 1
        await asyncio.sleep(0.02)
        return ["2x + 3 = 11", "x = 4"]

    monkeypatch.setattr(practice_engine, "blind_page_read", fake_blind)
    img = _blank_img()
    blind_task = asyncio.create_task(practice_engine.blind_page_read(img, "sk-test"))
    ext = {"steps": [{"text": "2x + 3 = 11"}, {"text": "x = 4"}], "overall_confidence": 0.95}
    res = await practice_engine.verify_steps(img, ext, "sk-test", blind_task=blind_task)
    assert calls["blind"] == 1
    assert all(s.get("verified") for s in res["steps"])
    assert res["blind_lines"] == ["2x + 3 = 11", "x = 4"]

    # Passing blind_lines directly (zoom reuse) makes 0 extra blind_page_read calls.
    ext2 = {"steps": [{"text": "2x + 3 = 11"}, {"text": "x = 4"}], "overall_confidence": 0.98}
    res2 = await practice_engine.verify_steps(img, ext2, "sk-test", blind_lines=res["blind_lines"])
    assert calls["blind"] == 1
    assert all(s.get("verified") for s in res2["steps"])


def test_refresh_station_rotation_extends_only_matching_unexpired_rot_cache():
    img_port = np.zeros((1600, 900, 3), dtype=np.uint8)
    img_land = np.zeros((900, 1600, 3), dtype=np.uint8)
    key = f"station-{uuid.uuid4().hex}"
    old_ts = time.monotonic() - 100.0
    practice_engine._rot_cache[key] = (90, old_ts, True)
    practice_engine._orient_cache.pop(key, None)
    try:
        # Wrong degrees (0 vs cached 90) or wrong aspect must NOT refresh.
        practice_engine.refresh_station_rotation(key, 0, img_port)
        assert practice_engine._rot_cache[key][1] == old_ts
        practice_engine.refresh_station_rotation(key, 90, img_land)
        assert practice_engine._rot_cache[key][1] == old_ts
        # Matching unexpired entry DOES refresh _rot_cache without touching _orient_cache.
        practice_engine.refresh_station_rotation(key, 90, img_port)
        deg, new_ts, is_port = practice_engine._rot_cache[key]
        assert deg == 90 and is_port is True and new_ts > old_ts + 50.0
        assert key not in practice_engine._orient_cache
        # Expired entry must NOT be revived.
        expired_ts = time.monotonic() - (practice_engine._ROT_TTL + 10.0)
        practice_engine._rot_cache[key] = (90, expired_ts, True)
        practice_engine.refresh_station_rotation(key, 90, img_port)
        assert practice_engine._rot_cache[key][1] == expired_ts
    finally:
        practice_engine._rot_cache.pop(key, None)


# ─── 5. Mark upright single-crop fast path + multi-line rejection + cancel ──

@pytest.mark.asyncio
async def test_mark_mistake_upright_fast_path_with_real_ink_lines(monkeypatch):
    from app.ocr import error_mark

    called = {"straighten": 0, "blind_crop": 0, "pinpoint": 0}
    blind_reply = {"lines": ["2x = 14"]}

    async def fake_straighten(*_a, **_kw):
        called["straighten"] += 1
        return _a[0]

    async def fake_blind(crop, *_a, is_crop=False, **_kw):
        if is_crop:
            called["blind_crop"] += 1
            return list(blind_reply["lines"])
        return None

    async def fake_pinpoint(_img, box, *_a, **_kw):
        called["pinpoint"] += 1
        return {"box": list(box), "kind": "exact", "token": "14"}

    monkeypatch.setattr(practice_engine, "straighten", fake_straighten)
    monkeypatch.setattr(practice_engine, "blind_page_read", fake_blind)
    monkeypatch.setattr(error_mark, "pinpoint", fake_pinpoint)

    # Real 900x1600 drawn multi-line page at normal spacing (~100 normalized units apart = 160 px).
    page = np.full((1600, 900, 3), 250, dtype=np.uint8)
    cv2.putText(page, "2x + 3 = 11", (100, 560), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (20, 20, 20), 4, cv2.LINE_AA)
    cv2.putText(page, "2x = 14", (100, 720), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (20, 20, 20), 4, cv2.LINE_AA)
    cv2.putText(page, "x = 7", (100, 880), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (20, 20, 20), 4, cv2.LINE_AA)

    q = SimpleNamespace(text="Solve: 2x + 3 = 11", final_answer="4", expected_steps=[])
    # Line 2 ("2x = 14") sits around y=675..730 px -> normalized y=422..456 in 0..1000.
    step = {"text": "2x = 14", "bbox": [90.0, 415.0, 450.0, 465.0], "verified": True}
    mark = await practice_service._mark_mistake(
        page, step, q, {"validation_status": "arithmetic_slip"}, "sk-test", "gpt-4o",
        steps=[step], idx=0, upright=True, use_local_ocr=False,
    )
    assert mark is not None and mark["kind"] == "exact"
    # Tightened box stayed centered on line 2 (~422..456), NOT line 1 (~322..356) or line 3 (~522..556).
    cy = (mark["box"][1] + mark["box"][3]) / 2.0
    assert 415.0 <= cy <= 465.0
    assert called["straighten"] == 0
    assert called["blind_crop"] == 1
    assert called["pinpoint"] == 1

    # Multi-line crop (offset model box capturing a neighbour line) MUST reject fast path and fall back.
    blind_reply["lines"] = ["2x + 3 = 11", "2x = 14"]
    monkeypatch.setattr(practice_service, "_ground_step", lambda *_a, **_kw: asyncio.sleep(0, result=None))
    mark_multi = await practice_service._mark_mistake(
        page, step, q, {"validation_status": "arithmetic_slip"}, "sk-test", "gpt-4o",
        steps=[step], idx=0, upright=True, use_local_ocr=False,
    )
    assert mark_multi is None
    assert called["straighten"] == 1


@pytest.mark.asyncio
async def test_station_mark_registry_orders_across_question_changes():
    key = f"st-{uuid.uuid4().hex}"
    seq_a = next(practice_service._station_mark_seq)  # e.g. Question A, attempt_no=7
    seq_b = next(practice_service._station_mark_seq)  # e.g. Question B, attempt_no=1 (newer!)
    t_a = asyncio.create_task(asyncio.sleep(10))
    t_b = asyncio.create_task(asyncio.sleep(10))
    t_late_a = asyncio.create_task(asyncio.sleep(10))
    try:
        practice_service._register_station_mark(key, seq_a, t_a)
        # Newer question B (attempt_no=1, higher seq_b) MUST cancel older question A's mark_task.
        practice_service._register_station_mark(key, seq_b, t_b)
        await asyncio.sleep(0)
        assert t_a.cancelled()
        assert not t_b.cancelled()
        # A late older task (seq_a < seq_b) cannot cancel or overwrite question B's mark_task.
        practice_service._register_station_mark(key, seq_a, t_late_a)
        await asyncio.sleep(0)
        assert t_late_a.cancelled()
        assert not t_b.cancelled()
        assert practice_service._station_mark_tasks[key][0] == seq_b
    finally:
        for t in (t_a, t_b, t_late_a):
            if not t.done():
                t.cancel()
        await asyncio.gather(t_a, t_b, t_late_a, return_exceptions=True)
        practice_service._station_mark_tasks.pop(key, None)


@pytest.mark.asyncio
async def test_long_poll_wait_and_mark_done_ends_immediately(db, client, monkeypatch):
    from app.models.practice_attempt import PracticeAttempt
    from app.models.practice_question import PracticeQuestion
    from app.models.practice_station import PracticeStation
    from app.models.session import Session
    from app.models.teacher import Teacher
    from app.security import create_station_token

    tid = uuid.uuid4()
    sid = uuid.uuid4()
    qid = uuid.uuid4()
    stid = uuid.uuid4()
    aid = uuid.uuid4()
    db.add(Teacher(id=tid, name="T", email=f"lp-{tid.hex[:6]}@example.com", password_hash="x"))
    db.add(Session(id=sid, teacher_id=tid, title="S", subject="Math", grade="8"))
    db.add(PracticeQuestion(
        id=qid, session_id=sid, position=0, text="Solve: 2x + 3 = 11", subject="Math",
        final_answer="4", answer_domain="algebraic", status="approved",
    ))
    db.add(PracticeStation(id=stid, session_id=sid, label="Rohan", active_question_id=qid))
    db.add(PracticeAttempt(
        id=aid, session_id=sid, station_id=stid, question_id=qid, attempt_no=1,
        student_label="Rohan", input_type="image", status="complete",
        error_step_index=0, recognized_steps=[{"text": "2x = 14"}],
        latency_ms_breakdown={},
    ))
    await db.commit()
    hdrs = {"Authorization": f"Bearer {create_station_token(stid, sid)}"}

    # Simulate _attach_mark finishing with mark=None -> sets mark_done=True and wakes wait_mark=true immediately.
    async def finish_no_mark():
        await asyncio.sleep(0.05)
        att = await db.get(PracticeAttempt, aid)
        att.latency_ms_breakdown = {"mark_done": True}
        await db.commit()
        attempt_events.notify(aid)

    t0 = time.monotonic()
    asyncio.create_task(finish_no_mark())
    resp = await client.get(f"/v1/practice-attempts/{aid}?wait=5&wait_mark=true", headers=hdrs)
    elapsed = time.monotonic() - t0
    assert resp.status_code == 200
    assert elapsed < 1.5
    assert resp.json()["latency_ms_breakdown"]["mark_done"] is True


# ─── 6. Long-poll wakeup helper + endpoint ──────────────────────────────────

@pytest.mark.asyncio
async def test_attempt_events_wakes_waiter_immediately():
    aid = uuid.uuid4()

    async def fire():
        await asyncio.sleep(0.02)
        attempt_events.notify(aid)

    t0 = time.monotonic()
    asyncio.create_task(fire())
    woke = await attempt_events.wait_for_change(aid, 5.0)
    elapsed = time.monotonic() - t0
    assert woke is True
    assert elapsed < 0.5
    assert str(aid) not in attempt_events._waiters


@pytest.mark.asyncio
async def test_process_attempt_cancels_overlapped_blind_read_when_rapidocr_verifies(db, tmp_path, monkeypatch):
    from app.models.practice_attempt import PracticeAttempt
    from app.models.practice_question import PracticeQuestion
    from app.models.practice_station import PracticeStation
    from app.models.session import Session
    from app.models.teacher import Teacher
    from app.ocr import hybrid_ocr

    tid = uuid.uuid4()
    sid = uuid.uuid4()
    qid = uuid.uuid4()
    stid = uuid.uuid4()
    aid = uuid.uuid4()
    db.add(Teacher(id=tid, name="T", email=f"t-{tid.hex[:6]}@example.com", password_hash="x"))
    db.add(Session(id=sid, teacher_id=tid, title="S", subject="Math", grade="8"))
    db.add(PracticeQuestion(
        id=qid, session_id=sid, position=0, text="Solve: 2x + 3 = 11", subject="Math",
        final_answer="4", answer_domain="algebraic", status="approved",
    ))
    db.add(PracticeStation(id=stid, session_id=sid, label="Rohan", active_question_id=qid))
    img = _blank_img()
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    img_file = tmp_path / "page.jpg"
    img_file.write_bytes(buf.tobytes())
    db.add(PracticeAttempt(
        id=aid, session_id=sid, station_id=stid, question_id=qid, attempt_no=1,
        student_label="Rohan", input_type="image", status="processing", image_path=str(img_file),
    ))
    await db.commit()

    blind_state = {"started": False, "cancelled": False}

    async def slow_blind(*_a, **_kw):
        blind_state["started"] = True
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            blind_state["cancelled"] = True
            raise
        return ["2x + 3 = 11", "x = 4"]

    async def fast_extract(*_a, **_kw):
        await asyncio.sleep(0.03)
        return {
            "steps": [
                {"text": "2x + 3 = 11", "bbox": [10, 10, 200, 50], "confidence": 0.96},
                {"text": "x = 4", "bbox": [10, 60, 120, 100], "confidence": 0.96},
            ],
            "overall_confidence": 0.96,
            "empty_reason": "none",
            "diagram_context": None,
        }

    async def fast_ocr(*_a, **_kw):
        return hybrid_ocr.OcrPass(
            rows=[
                hybrid_ocr.OcrRow("2x + 3 = 11", 0.98, [10.0, 10.0, 200.0, 50.0]),
                hybrid_ocr.OcrRow("x = 4", 0.97, [10.0, 60.0, 120.0, 100.0]),
            ],
            engine="rapidocr", elapsed_ms=12.0, level=True,
        )

    async def fast_validate(*_a, **_kw):
        return {
            "validation_status": "solved", "error_step_index": None, "misconception_code": None,
            "reason_code": "solved", "confidence": 0.99, "source": "cloud", "column_hint": None,
        }

    s = Settings(
        environment="test", openai_api_key="sk-test", practice_hybrid_ocr_enabled=True,
        practice_vision_zoom=False, practice_mark_mistakes=False,
    )
    monkeypatch.setattr("app.config.get_settings", lambda: s)
    monkeypatch.setattr(practice_engine, "orient", lambda im, *_a, **_kw: asyncio.sleep(0, result=im))
    monkeypatch.setattr(practice_engine, "blind_page_read", slow_blind)
    monkeypatch.setattr(practice_engine, "extract_steps", fast_extract)
    monkeypatch.setattr(hybrid_ocr, "run_local_ocr", fast_ocr)
    monkeypatch.setattr(practice_service, "validate_step", fast_validate)

    res = await practice_service.process_attempt(aid, db, image_bytes=buf.tobytes())
    assert res.status == "complete"
    assert res.validation_status == "solved"
    assert res.latency_ms_breakdown.get("verified_by") == "rapidocr"
    assert blind_state["started"] is True
    assert blind_state["cancelled"] is True
    assert "orient_ms" in res.latency_ms_breakdown
    assert "verify_ms" in res.latency_ms_breakdown


# ─── 7. Orient _rot_cache fast hit, duplicate-confirm skip, prose upright ───

@pytest.mark.asyncio
async def test_orient_rot_cache_uses_2_checks_and_catches_180_flip(monkeypatch):
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache.clear()
    read_calls = 0

    upright_img = np.zeros((800, 600, 3), np.uint8)
    upright_img[:20, :] = 255
    flipped_img = cv2.rotate(upright_img, cv2.ROTATE_180)
    blank_img = np.zeros((800, 600, 3), np.uint8)
    landscape = np.zeros((600, 800, 3), np.uint8)

    def smart_readability(im):
        nonlocal read_calls
        read_calls += 1
        return 6.0 if np.array_equal(im, upright_img) else 0.0

    async def fake_model_rot(_im, _key):
        return 0

    monkeypatch.setattr(practice_engine, "_rotate_cardinal", lambda im: im)
    monkeypatch.setattr(practice_engine, "_readability", smart_readability)
    monkeypatch.setattr(practice_engine, "_model_rotation", fake_model_rot)
    monkeypatch.setattr(practice_engine, "deskew", lambda im: im)

    # First capture (unreadable handwriting -> 0.0) populates _rot_cache = (0, now, True).
    await practice_engine.orient(blank_img, "sk-test", "st-rot-fast")
    assert read_calls == 8  # 1 base + 7 variants on cold miss
    # Second handwriting capture hits _rot_cache and runs ONLY 2 checks (0 and 180), not 8.
    read_calls = 0
    await practice_engine.orient(blank_img, "sk-test", "st-rot-fast")
    assert read_calls == 2
    # Readable page turned 180 deg MUST invalidate warm _rot_cache and rotate back upright!
    fixed = await practice_engine.orient(flipped_img, "sk-test", "st-rot-fast")
    assert np.array_equal(fixed, upright_img)
    # Aspect flip also invalidates _rot_cache cleanly.
    practice_engine._orient_cache.clear()
    practice_engine._rot_cache["st-rot-fast"] = (0, time.monotonic(), True)
    read_calls = 0
    await practice_engine.orient(landscape, "sk-test", "st-rot-fast")
    assert read_calls == 8


@pytest.mark.asyncio
async def test_validate_step_skips_duplicate_confirm_when_resolved_models_match(monkeypatch):
    calls: list[str] = []

    async def fake_validate_cloud(_prompt, _key, _timeout, _sys, model):
        calls.append(model)
        return {
            "validation_status": "conceptual_misconception",
            "error_step_index": 0,
            "misconception_code": None,
            "reason_code": "wrong_tense",
            "confidence": 90,
        }

    monkeypatch.setattr(practice_service, "_validate_cloud", fake_validate_cloud)
    q = SimpleNamespace(
        text="Rewrite in the past tense: She walks to school.",
        subject="demo",
        answer_domain="other",
        final_answer="She walked to school.",
        expected_solution_graph=None,
        accepted_approaches=[],
        known_misconceptions=[],
        grading_rubric=None,
    )
    steps = [{"text": "She went to school"}]

    # When both models resolve to the same model (e.g. claude-cli -> "sonnet"), call only ONCE.
    monkeypatch.setattr(llm_client, "resolve_chat_model", lambda _m, **_kw: "sonnet")
    calls.clear()
    await practice_service.validate_step(
        q, steps, None,
        ollama_base_url="", ollama_model="", openai_api_key="cli-local", local_enabled=False,
        cloud_model="gpt-4.1-mini", confirm_model="gpt-4o",
    )
    assert calls == ["gpt-4.1-mini"]

    # When resolved models differ (e.g. OpenAI gpt-4.1-mini vs gpt-4o), confirm STILL runs.
    monkeypatch.setattr(llm_client, "resolve_chat_model", lambda m, **_kw: m)
    calls.clear()
    await practice_service.validate_step(
        q, steps, None,
        ollama_base_url="", ollama_model="", openai_api_key="sk-test", local_enabled=False,
        cloud_model="gpt-4.1-mini", confirm_model="gpt-4o",
    )
    assert calls == ["gpt-4.1-mini", "gpt-4o"]


@pytest.mark.asyncio
async def test_prose_demo_question_skips_speculative_blind_read_and_marks_upright(db, tmp_path, monkeypatch):
    from app import tutor
    from app.models.practice_attempt import PracticeAttempt
    from app.models.practice_question import PracticeQuestion
    from app.models.practice_station import PracticeStation
    from app.models.session import Session
    from app.models.teacher import Teacher

    tid, sid, qid, stid, aid = (uuid.uuid4() for _ in range(5))
    db.add(Teacher(id=tid, name="T", email=f"pr-{tid.hex[:6]}@example.com", password_hash="x"))
    db.add(Session(id=sid, teacher_id=tid, title="S", subject="demo", grade="5"))
    db.add(PracticeQuestion(
        id=qid, session_id=sid, position=0,
        text="Rewrite in the past tense: She walks to school.",
        subject="demo", answer_domain="other", final_answer="She walked to school.", status="approved",
    ))
    db.add(PracticeStation(id=stid, session_id=sid, label="Rohan", active_question_id=qid))
    img = _blank_img()
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    img_file = tmp_path / "prose.jpg"
    img_file.write_bytes(buf.tobytes())
    db.add(PracticeAttempt(
        id=aid, session_id=sid, station_id=stid, question_id=qid, attempt_no=1,
        student_label="Rohan", input_type="image", status="processing", image_path=str(img_file),
    ))
    await db.commit()

    seen = {"blind": 0, "mark_upright": None}

    async def fake_blind(*_a, **_kw):
        seen["blind"] += 1
        return ["She went to school"]

    async def fake_extract(*_a, **_kw):
        return {
            "steps": [{"text": "She went to school", "bbox": [50, 100, 500, 160], "confidence": 0.95}],
            "overall_confidence": 0.95,
            "empty_reason": "none",
            "diagram_context": None,
        }

    async def fake_validate(*_a, **_kw):
        return {
            "validation_status": "conceptual_misconception", "error_step_index": 0,
            "misconception_code": None, "reason_code": "wrong_verb",
            "confidence": 0.92, "source": "cloud", "column_hint": None,
        }

    async def fake_reread(*_a, **_kw):
        return ("She went to school", 0.95)

    async def fake_respond(_db, attempt, *_a, **_kw):
        attempt.hint_text = "Change the verb walks to past tense."

    async def fake_mark(*_a, upright=False, **_kw):
        seen["mark_upright"] = upright
        return None

    s = Settings(
        environment="test", openai_api_key="sk-test", practice_hybrid_ocr_enabled=False,
        practice_vision_zoom=False, practice_mark_mistakes=True,
    )
    monkeypatch.setattr("app.config.get_settings", lambda: s)
    monkeypatch.setattr(practice_engine, "orient", lambda im, *_a, **_kw: asyncio.sleep(0, result=im))
    monkeypatch.setattr(practice_engine, "blind_page_read", fake_blind)
    monkeypatch.setattr(practice_engine, "extract_steps", fake_extract)
    monkeypatch.setattr(practice_engine, "reread_step", fake_reread)
    monkeypatch.setattr(practice_service, "validate_step", fake_validate)
    monkeypatch.setattr(practice_service, "_mark_mistake", fake_mark)
    monkeypatch.setattr(tutor, "respond", fake_respond)

    res = await practice_service.process_attempt(aid, db, image_bytes=buf.tobytes())
    await asyncio.sleep(0.05)
    assert res.status == "complete"
    assert seen["blind"] == 0
    assert seen["mark_upright"] is True
