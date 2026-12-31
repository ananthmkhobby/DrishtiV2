"""
Local dev-only OpenAI-compatible adapter backed by the locally logged-in `claude` or `codex` CLI.

Lets a developer test DrishtiV2 end-to-end (including vision handwriting reads, grading, and hints)
using an existing Claude or Codex subscription on their dev machine instead of burning API tokens.

Safety guards:
- Blocked outside development/test environments (both in validate_runtime_settings and on every call).
- Strips ANTHROPIC_API_KEY / OPENAI_API_KEY / *_BASE_URL from the CLI subprocess environment so the
  CLI always runs against the local subscription login and never accidentally bills an API key.
- Runs in a fresh empty temporary directory with tools disabled (`claude --tools ""`, `codex -s read-only`),
  no session persistence (`--no-session-persistence` / `--ephemeral`), and strict timeout cleanup.
"""
from __future__ import annotations

import asyncio
import base64
import glob
import json
import logging
import os
import re
import shutil
import tempfile
import time
from types import SimpleNamespace
from typing import Any

from app import ai_usage

logger = logging.getLogger(__name__)


def find_cli_binary(name: str) -> str | None:
    """Locate `claude` or `codex` on PATH or in standard user install dirs (for systemd services)."""
    found = shutil.which(name)
    if found:
        return found
    home = os.path.expanduser("~")
    candidates = [os.path.join(home, ".local", "bin", name)]
    # Check newest nvm Node version bin dirs (e.g. ~/.nvm/versions/node/v26.15.1/bin/codex).
    candidates.extend(sorted(glob.glob(os.path.join(home, ".nvm", "versions", "node", "*", "bin", name)), reverse=True))
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _subprocess_env(binary: str, *, strip_vars: tuple[str, ...]) -> dict[str, str]:
    env = dict(os.environ)
    for var in strip_vars:
        env.pop(var, None)
    bin_dir = os.path.dirname(os.path.abspath(binary))
    cur_path = env.get("PATH", "")
    if bin_dir and bin_dir not in cur_path.split(os.pathsep):
        env["PATH"] = f"{bin_dir}{os.pathsep}{cur_path}" if cur_path else bin_dir
    return env

_DATA_URL_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)
_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)
_EXT_BY_MEDIA = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _strip_json_fence(text: str) -> str:
    stripped = (text or "").strip()
    m = _JSON_FENCE_RE.match(stripped)
    return m.group(1).strip() if m else stripped


def _wants_json(response_format: Any) -> bool:
    if isinstance(response_format, dict):
        return response_format.get("type") in {"json_object", "json_schema"}
    return False


def _extract_messages(
    messages: list[dict[str, Any]],
    *,
    want_json: bool,
) -> tuple[str, str, list[tuple[str, str]]]:
    """
    Flatten OpenAI chat messages into:
      (system_prompt, user_prompt, [(media_type, base64_data), ...])
    """
    system_parts: list[str] = []
    turns: list[tuple[str, str]] = []
    images: list[tuple[str, str]] = []

    for msg in messages or []:
        role = str(msg.get("role") or "user").strip().lower()
        content = msg.get("content")
        text_chunks: list[str] = []
        if isinstance(content, str):
            text_chunks.append(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = part.get("type")
                if ptype == "text":
                    txt = str(part.get("text") or "")
                    if txt:
                        text_chunks.append(txt)
                elif ptype == "image_url":
                    url_obj = part.get("image_url") or {}
                    url = url_obj.get("url") if isinstance(url_obj, dict) else str(url_obj)
                    m = _DATA_URL_RE.match((url or "").strip())
                    if m:
                        media = m.group(1).lower()
                        if media == "image/jpg":
                            media = "image/jpeg"
                        images.append((media, m.group(2).strip()))
        joined = "\n".join(c for c in text_chunks if c).strip()
        if role == "system":
            if joined:
                system_parts.append(joined)
        elif joined:
            turns.append((role, joined))

    if len(turns) == 1 and turns[0][0] == "user":
        user_prompt = turns[0][1]
    else:
        lines = []
        for role, text in turns:
            label = "Assistant" if role == "assistant" else "User"
            lines.append(f"{label}:\n{text}")
        user_prompt = "\n\n".join(lines).strip()

    if want_json:
        suffix = "Reply ONLY with a single valid JSON object. Do not include markdown fences or extra commentary."
        user_prompt = f"{user_prompt}\n\n{suffix}" if user_prompt else suffix

    return "\n\n".join(system_parts).strip(), user_prompt, images


def _make_response(content: str, model: str, prompt_tokens: int = 0, completion_tokens: int = 0) -> Any:
    return SimpleNamespace(
        model=model,
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )


async def _run_subprocess(
    cmd: list[str],
    *,
    stdin_bytes: bytes,
    cwd: str,
    env: dict[str, str],
    timeout_sec: float,
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(stdin_bytes), timeout=timeout_sec)
    except asyncio.TimeoutError:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise TimeoutError(f"{cmd[0]} CLI timed out after {timeout_sec:.0f}s") from None
    except BaseException:
        # Always kill and reap the CLI subprocess on CancelledError or any abort so cancelled
        # speculative reads never leave orphan `claude`/`codex` processes behind.
        if proc.returncode is None:
            proc.kill()
            try:
                await proc.wait()
            except BaseException:
                pass
        raise
    return proc.returncode or 0, stdout_b.decode("utf-8", errors="replace"), stderr_b.decode("utf-8", errors="replace")


async def _call_claude_cli(
    *,
    model: str,
    system_prompt: str,
    user_prompt: str,
    images: list[tuple[str, str]],
    want_json: bool,
    timeout_sec: float,
) -> Any:
    binary = find_cli_binary("claude")
    if not binary:
        raise RuntimeError("claude CLI is not installed or not on PATH (required for LLM_PROVIDER=claude-cli)")

    content_blocks: list[dict[str, Any]] = []
    if user_prompt:
        content_blocks.append({"type": "text", "text": user_prompt})
    for media_type, b64_data in images:
        content_blocks.append({
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": b64_data},
        })
    if not content_blocks:
        content_blocks.append({"type": "text", "text": ""})

    stream_payload = json.dumps({
        "type": "user",
        "message": {"role": "user", "content": content_blocks},
    }) + "\n"

    cmd = [
        binary,
        "-p",
        "--no-session-persistence",
        "--tools",
        "",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--verbose",
    ]
    if model:
        cmd.extend(["--model", model])
    if system_prompt:
        cmd.extend(["--system-prompt", system_prompt])

    env = _subprocess_env(binary, strip_vars=("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"))

    with tempfile.TemporaryDirectory(prefix="drishti-claude-cli-") as td:
        rc, stdout, stderr = await _run_subprocess(
            cmd,
            stdin_bytes=stream_payload.encode("utf-8"),
            cwd=td,
            env=env,
            timeout_sec=timeout_sec,
        )

    result_event: dict[str, Any] | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "result":
            result_event = ev

    if rc != 0 or result_event is None or result_event.get("is_error"):
        detail = (result_event or {}).get("result") or stderr.strip() or stdout.strip() or f"exit code {rc}"
        raise RuntimeError(f"claude-cli failed: {detail[:300]}")

    text = str(result_event.get("result") or "")
    if want_json:
        text = _strip_json_fence(text)

    usage = result_event.get("usage") or {}
    prompt_toks = int(
        (usage.get("input_tokens") or 0)
        + (usage.get("cache_creation_input_tokens") or 0)
        + (usage.get("cache_read_input_tokens") or 0)
    )
    completion_toks = int(usage.get("output_tokens") or 0)
    return _make_response(text, model or "claude-cli", prompt_toks, completion_toks)


async def _call_codex_cli(
    *,
    model: str,
    system_prompt: str,
    user_prompt: str,
    images: list[tuple[str, str]],
    want_json: bool,
    timeout_sec: float,
) -> Any:
    binary = find_cli_binary("codex")
    if not binary:
        raise RuntimeError("codex CLI is not installed or not on PATH (required for LLM_PROVIDER=codex-cli)")

    full_prompt = f"{system_prompt}\n\n{user_prompt}".strip() if system_prompt else user_prompt

    env = _subprocess_env(binary, strip_vars=("OPENAI_API_KEY", "OPENAI_BASE_URL"))

    with tempfile.TemporaryDirectory(prefix="drishti-codex-cli-") as td:
        img_paths: list[str] = []
        for idx, (media_type, b64_data) in enumerate(images):
            ext = _EXT_BY_MEDIA.get(media_type, ".jpg")
            path = os.path.join(td, f"img_{idx}{ext}")
            with open(path, "wb") as f:
                f.write(base64.b64decode(b64_data))
            img_paths.append(path)

        out_path = os.path.join(td, "last_message.txt")
        cmd = [
            binary,
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-c",
            'model_reasoning_effort="low"',
        ]
        if model:
            cmd.extend(["-m", model])
        for p in img_paths:
            cmd.extend(["-i", p])
        cmd.extend(["-o", out_path, "-"])

        rc, stdout, stderr = await _run_subprocess(
            cmd,
            stdin_bytes=full_prompt.encode("utf-8"),
            cwd=td,
            env=env,
            timeout_sec=timeout_sec,
        )
        text = ""
        if os.path.exists(out_path):
            with open(out_path, encoding="utf-8", errors="replace") as f:
                text = f.read().strip()

    if rc != 0 or not text:
        detail = stderr.strip() or stdout.strip() or f"exit code {rc}"
        raise RuntimeError(f"codex-cli failed: {detail[:300]}")

    if want_json:
        text = _strip_json_fence(text)
    return _make_response(text, model or "codex-cli")


class _CLICompletions:
    def __init__(self, provider: str) -> None:
        self._provider = provider

    async def create(
        self,
        *,
        model: str = "",
        messages: list[dict[str, Any]] | None = None,
        response_format: Any = None,
        timeout: float | None = None,
        **_ignored: Any,
    ) -> Any:
        want_json = _wants_json(response_format)
        system_prompt, user_prompt, images = _extract_messages(messages or [], want_json=want_json)
        timeout_sec = max(float(timeout or 60.0), 30.0)
        label = ai_usage.caller_label(depth=2, default=self._provider)
        img_count = len(images)
        img_bytes = sum(
            max(0, (len(b64) * 3) // 4 - (2 if b64.endswith("==") else 1 if b64.endswith("=") else 0))
            for _, b64 in images
        )
        t0 = time.monotonic()
        if self._provider == "claude-cli":
            resp = await _call_claude_cli(
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                images=images,
                want_json=want_json,
                timeout_sec=timeout_sec,
            )
        elif self._provider == "codex-cli":
            resp = await _call_codex_cli(
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                images=images,
                want_json=want_json,
                timeout_sec=timeout_sec,
            )
        else:
            raise RuntimeError(f"Unsupported CLI LLM provider: {self._provider}")

        duration_ms = (time.monotonic() - t0) * 1000.0
        ai_usage.record(label, resp.model, resp, images=img_count, image_bytes=img_bytes, duration_ms=duration_ms)
        return resp


class CLILLMClient:
    """Drop-in subset of AsyncOpenAI supporting `await client.chat.completions.create(...)`."""

    def __init__(self, provider: str) -> None:
        self.provider = provider
        self.chat = SimpleNamespace(completions=_CLICompletions(provider))

    async def close(self) -> None:
        return None
