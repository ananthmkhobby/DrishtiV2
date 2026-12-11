"""Device Wi-Fi setup. nmcli and the internet check are faked: these run on any machine."""
import pytest
from httpx import AsyncClient

from app.routers import wifi

V1 = "/v1/wifi"


@pytest.fixture
def no_nmcli(monkeypatch):
    monkeypatch.setattr(wifi.shutil, "which", lambda name: None)


@pytest.fixture
def nmcli(monkeypatch):
    """Pretend nmcli exists; tests set .out / .code and read .calls."""
    class State:
        calls: list[tuple] = []
        out = ""
        code = 0
        online = True

    s = State()
    s.calls = []
    monkeypatch.setattr(wifi.shutil, "which", lambda name: "/usr/bin/nmcli")

    async def fake(*args, timeout=40):
        s.calls.append(args)
        return s.code, s.out

    async def online():
        return s.online

    monkeypatch.setattr(wifi, "_nmcli", fake)
    monkeypatch.setattr(wifi, "_online", online)
    return s


def test_split_handles_escaped_colons_and_backslashes():
    assert wifi._split("Home:80:WPA2") == ["Home", "80", "WPA2"]
    assert wifi._split(r"My\:Net:55:WPA2") == ["My:Net", "55", "WPA2"]
    assert wifi._split(r"back\\slash:10:") == ["back\\slash", "10", ""]
    assert wifi._split("") == [""]


@pytest.mark.asyncio
async def test_status_without_nmcli_reports_unsupported(client: AsyncClient, no_nmcli, monkeypatch):
    async def online():
        return False

    monkeypatch.setattr(wifi, "_online", online)
    assert (await client.get(f"{V1}/status")).json() == {"supported": False, "online": False}


@pytest.mark.asyncio
async def test_status_with_nmcli_and_internet(client: AsyncClient, nmcli):
    assert (await client.get(f"{V1}/status")).json() == {"supported": True, "online": True}


@pytest.mark.asyncio
async def test_networks_without_nmcli_is_empty(client: AsyncClient, no_nmcli):
    assert (await client.get(f"{V1}/networks")).json() == {"supported": False, "networks": []}


@pytest.mark.asyncio
async def test_networks_are_deduplicated_sorted_and_marked_secured(client: AsyncClient, nmcli):
    nmcli.out = "\n".join([
        "Home:40:WPA2", "Home:82:WPA2", "Cafe:60:", r"Guest\:5G:70:WPA1 WPA2", ":90:WPA2", "Open:30:--",
    ])
    nets = (await client.get(f"{V1}/networks")).json()["networks"]
    assert [n["ssid"] for n in nets] == ["Home", "Guest:5G", "Cafe", "Open"]  # hidden ("") dropped, best signal kept
    assert nets[0] == {"ssid": "Home", "signal": 82, "secured": True}
    assert {n["ssid"]: n["secured"] for n in nets} == {"Home": True, "Guest:5G": True, "Cafe": False, "Open": False}
    assert any(c[:3] == ("device", "wifi", "rescan") for c in nmcli.calls)


@pytest.mark.asyncio
async def test_networks_scan_failure_is_a_502(client: AsyncClient, nmcli):
    nmcli.code = 1
    r = await client.get(f"{V1}/networks")
    assert r.status_code == 502 and r.json()["error"] == "WIFI_SCAN_FAILED"


@pytest.mark.asyncio
async def test_connect_passes_credentials_as_arguments_never_through_a_shell(client: AsyncClient, nmcli):
    r = await client.post(f"{V1}/connect", json={"ssid": "Home; rm -rf /", "password": "pa ss$(whoami)word"})
    assert r.status_code == 200 and r.json() == {"connected": True, "online": True}
    assert nmcli.calls[-1] == ("device", "wifi", "connect", "Home; rm -rf /", "password", "pa ss$(whoami)word")


@pytest.mark.asyncio
async def test_connect_to_an_open_network_sends_no_password(client: AsyncClient, nmcli):
    await client.post(f"{V1}/connect", json={"ssid": "Cafe"})
    assert nmcli.calls[-1] == ("device", "wifi", "connect", "Cafe")


@pytest.mark.asyncio
async def test_connect_failure_is_a_400_that_does_not_leak_nmcli_output_or_the_password(client: AsyncClient, nmcli):
    nmcli.code, nmcli.out = 4, "Error: Connection activation failed. secret=hunter2hunter2"
    r = await client.post(f"{V1}/connect", json={"ssid": "Home", "password": "hunter2hunter2"})
    assert r.status_code == 400 and r.json()["error"] == "WIFI_FAILED"
    assert "hunter2" not in r.text and "Error:" not in r.text


@pytest.mark.asyncio
async def test_connect_without_nmcli_is_501(client: AsyncClient, no_nmcli):
    r = await client.post(f"{V1}/connect", json={"ssid": "Home", "password": "12345678"})
    assert r.status_code == 501 and r.json()["error"] == "WIFI_UNSUPPORTED"


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [{"ssid": ""}, {"ssid": "x" * 33}, {"ssid": "Home", "password": "x" * 64}, {}])
async def test_connect_validates_input(client: AsyncClient, nmcli, body):
    assert (await client.post(f"{V1}/connect", json=body)).status_code == 422
    assert nmcli.calls == []
