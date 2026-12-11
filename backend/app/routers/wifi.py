"""
Wi-Fi setup for the Drishti device (first screen after the box is opened).

The backend runs on the device itself (see deploy/pi-setup.sh), so it can drive NetworkManager with nmcli.
Anywhere nmcli is missing (a laptop in development) supported is false and the screen only reports whether
the internet is reachable. Open on purpose: it runs before the device has any token. The password is passed to
nmcli as an argument list (no shell) and never logged.
"""
import asyncio
import shutil

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.exceptions import ACIError

router = APIRouter(prefix="/wifi", tags=["Wi-Fi"])


async def _nmcli(*args: str, timeout: float = 40) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        "nmcli", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 1, "timed out"
    return proc.returncode or 0, out.decode(errors="replace").strip()


async def _online() -> bool:
    try:
        async with httpx.AsyncClient(timeout=4) as c:
            await c.get("https://www.gstatic.com/generate_204")
        return True
    except Exception:
        return False


def _split(line: str) -> list[str]:
    """nmcli -t escapes ':' and '\\' inside fields."""
    out, cur, i = [], "", 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur += line[i + 1]
            i += 2
            continue
        if ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    out.append(cur)
    return out


@router.get("/status")
async def status():
    return {"supported": shutil.which("nmcli") is not None, "online": await _online()}


@router.get("/networks")
async def networks():
    if not shutil.which("nmcli"):
        return {"supported": False, "networks": []}
    await _nmcli("device", "wifi", "rescan", timeout=10)
    code, out = await _nmcli("-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list")
    if code != 0:
        raise ACIError("WIFI_SCAN_FAILED", "Couldn't look for Wi-Fi networks", 502)
    best: dict[str, dict] = {}
    for line in out.splitlines():
        ssid, signal, security = (_split(line) + ["", "", ""])[:3]
        if ssid and (ssid not in best or int(signal or 0) > best[ssid]["signal"]):
            best[ssid] = {"ssid": ssid, "signal": int(signal or 0), "secured": bool(security.strip("-"))}
    return {"supported": True, "networks": sorted(best.values(), key=lambda n: -n["signal"])}


class ConnectIn(BaseModel):
    ssid: str = Field(min_length=1, max_length=32)
    password: str = Field(default="", max_length=63)


@router.post("/connect")
async def connect(body: ConnectIn):
    if not shutil.which("nmcli"):
        raise ACIError("WIFI_UNSUPPORTED", "Wi-Fi can't be set up from this device", 501)
    args = ["device", "wifi", "connect", body.ssid]
    if body.password:
        args += ["password", body.password]
    code, out = await _nmcli(*args)
    if code != 0:
        raise ACIError("WIFI_FAILED", "Couldn't connect. Check the password and try again.", 400)
    return {"connected": True, "online": await _online()}
