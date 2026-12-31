"""Unit tests for local dev-only `claude-cli` and `codex-cli` LLM providers."""
from __future__ import annotations

import asyncio
import base64
import json

import pytest

from app import ai_usage, cli_llm_adapter, llm_client
from app.config import Settings, validate_runtime_settings
from app.services import child_safety


def test_cli_providers_blocked_in_production_and_staging():
    for env in ("production", "staging"):
        for prov in ("claude-cli", "codex-cli"):
            s = Settings(
                environment=env,
                skip_auth=False,
                jwt_secret_key="a-very-strong-production-secret-key",
                llm_provider=prov,
            )
            with pytest.raises(RuntimeError, match="local development/test only"):
                validate_runtime_settings(s)
            assert llm_client.effective_chat_api_key(s) == ""
            with pytest.raises(RuntimeError, match="local dev/test only"):
                llm_client.get_chat_client(settings=s)


def test_cli_providers_reject_base_url_and_keep_openai_services_isolated():
    for prov in ("claude-cli", "codex-cli"):
        s_bad = Settings(environment="development", llm_provider=prov, llm_base_url="https://evil.example/v1")
        with pytest.raises(RuntimeError, match="LLM_BASE_URL cannot be set"):
            validate_runtime_settings(s_bad)
        assert llm_client.effective_chat_api_key(s_bad) == ""

        s_dev = Settings(environment="test", llm_provider=prov, openai_api_key="")
        validate_runtime_settings(s_dev)
        assert llm_client.effective_chat_api_key(s_dev) == "cli-local"
        # Explicit external base_url override must still fail closed.
        with pytest.raises(RuntimeError, match="LLM_API_KEY must be configured"):
            llm_client.get_chat_client(base_url="https://explicit.invalid/v1", settings=s_dev)
        # Pinned OpenAI client must NOT receive the "cli-local" placeholder when openai_api_key is unset.
        import openai

        with pytest.raises(openai.OpenAIError):
            llm_client.get_openai_client("cli-local", settings=s_dev)
        s_with_oai = Settings(environment="test", llm_provider=prov, openai_api_key="sk-real-openai")
        pinned = llm_client.get_openai_client("cli-local", settings=s_with_oai)
        assert pinned.api_key == "sk-real-openai"


def test_cli_provider_model_resolution_defaults_and_overrides():
    s_claude = Settings(environment="test", llm_provider="claude-cli")
    assert llm_client.resolve_chat_model("gpt-4o", vision=True, settings=s_claude) == "sonnet"
    assert llm_client.resolve_chat_model("gpt-4.1-mini", vision=False, settings=s_claude) == "sonnet"

    s_claude_ov = Settings(
        environment="test", llm_provider="claude-cli", llm_vision_model="opus", llm_text_model="haiku"
    )
    assert llm_client.resolve_chat_model("gpt-4o", vision=True, settings=s_claude_ov) == "opus"
    assert llm_client.resolve_chat_model("gpt-4.1-mini", vision=False, settings=s_claude_ov) == "haiku"

    s_codex = Settings(environment="test", llm_provider="codex-cli")
    assert llm_client.resolve_chat_model("gpt-4o", vision=True, settings=s_codex) == ""
    s_codex_ov = Settings(environment="test", llm_provider="codex-cli", llm_vision_model="gpt-5.4")
    assert llm_client.resolve_chat_model("gpt-4o", vision=True, settings=s_codex_ov) == "gpt-5.4"


@pytest.mark.asyncio
async def test_child_safety_fails_closed_when_cli_provider_has_no_openai_key(monkeypatch):
    s = Settings(environment="test", llm_provider="claude-cli", openai_api_key="")
    monkeypatch.setattr("app.config.get_settings", lambda: s)
    assert await child_safety.is_safe(["hello child"], "cli-local") is False


@pytest.mark.asyncio
async def test_claude_cli_adapter_sends_images_strips_api_keys_and_unwraps_json(monkeypatch):
    captured: dict = {}

    async def fake_run(cmd, *, stdin_bytes, cwd, env, timeout_sec):
        captured["cmd"] = cmd
        captured["stdin"] = json.loads(stdin_bytes.decode("utf-8"))
        captured["env"] = env
        out = json.dumps({
            "type": "result",
            "is_error": False,
            "result": '```json\n{"steps": [{"text": "x = 4"}]}\n```',
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 12},
        })
        return 0, out + "\n", ""

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-be-stripped")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://bad.example")
    monkeypatch.setattr(cli_llm_adapter.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli_llm_adapter, "_run_subprocess", fake_run)

    tracker = ai_usage.start()
    s = Settings(environment="test", llm_provider="claude-cli")
    client = llm_client.get_chat_client(settings=s)
    fake_b64 = base64.b64encode(b"\xff\xd8\xffdemo").decode("ascii")
    resp = await client.chat.completions.create(
        model="sonnet",
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": "Grade carefully."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Read this page"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{fake_b64}"}},
                ],
            },
        ],
    )

    assert json.loads(resp.choices[0].message.content) == {"steps": [{"text": "x = 4"}]}
    assert resp.usage.prompt_tokens == 15
    assert resp.usage.completion_tokens == 12
    assert tracker.summary()["calls"] == 1
    assert "ANTHROPIC_API_KEY" not in captured["env"]
    assert "ANTHROPIC_BASE_URL" not in captured["env"]
    assert "--tools" in captured["cmd"] and "--system-prompt" in captured["cmd"]
    blocks = captured["stdin"]["message"]["content"]
    assert blocks[1]["type"] == "image"
    assert blocks[1]["source"]["media_type"] == "image/jpeg"
    assert blocks[1]["source"]["data"] == fake_b64


@pytest.mark.asyncio
async def test_codex_cli_adapter_writes_images_strips_openai_key_and_reads_output(monkeypatch):
    captured: dict = {}

    async def fake_run(cmd, *, stdin_bytes, cwd, env, timeout_sec):
        captured["cmd"] = cmd
        captured["stdin"] = stdin_bytes.decode("utf-8")
        captured["env"] = env
        # Verify the attached image file exists inside temp dir.
        img_idx = cmd.index("-i") + 1
        with open(cmd[img_idx], "rb") as f:
            captured["img_bytes"] = f.read()
        out_idx = cmd.index("-o") + 1
        with open(cmd[out_idx], "w", encoding="utf-8") as f:
            f.write('```json\n{"rotate": 0}\n```')
        return 0, "", ""

    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-should-be-stripped")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://bad.example")
    monkeypatch.setattr(cli_llm_adapter.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(cli_llm_adapter, "_run_subprocess", fake_run)

    s = Settings(environment="test", llm_provider="codex-cli")
    client = llm_client.get_chat_client(settings=s)
    raw = b"\x89PNG\r\n\x1a\nfake"
    b64 = base64.b64encode(raw).decode("ascii")
    resp = await client.chat.completions.create(
        model="",
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Check rotation"},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }
        ],
    )

    assert json.loads(resp.choices[0].message.content) == {"rotate": 0}
    assert captured["img_bytes"] == raw
    assert "OPENAI_API_KEY" not in captured["env"]
    assert "OPENAI_BASE_URL" not in captured["env"]
    assert "--ephemeral" in captured["cmd"] and "-s" in captured["cmd"]


@pytest.mark.asyncio
async def test_cli_subprocess_timeout_kills_process(monkeypatch):
    killed = {"flag": False, "waited": False}

    class FakeProc:
        returncode = None

        async def communicate(self, _data):
            await asyncio.sleep(5)
            return b"", b""

        def kill(self):
            killed["flag"] = True

        async def wait(self):
            killed["waited"] = True
            return -9

    async def fake_exec(*_args, **_kwargs):
        return FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    with pytest.raises(TimeoutError, match="timed out"):
        await cli_llm_adapter._run_subprocess(
            ["claude", "-p"], stdin_bytes=b"", cwd="/tmp", env={}, timeout_sec=0.05
        )
    assert killed["flag"] is True
    assert killed["waited"] is True
