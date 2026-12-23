"""Tests for the Supervisor client (no Home Assistant needed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from aiohasupervisor import SupervisorClient as HassSupervisorClient
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
import pytest

_spec = importlib.util.spec_from_file_location(
    "supervisor",
    Path(__file__).parents[1] / "custom_components" / "github_private_apps" / "supervisor.py",
)
supervisor_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(supervisor_mod)
SupervisorClient = supervisor_mod.SupervisorClient
SupervisorError = supervisor_mod.SupervisorError

RELAY_URL = "http://172.30.32.1:48123/s3cret/owner/repo.git"


@pytest.fixture
async def fake():
    """Fake Supervisor: (client, requests seen, {(method, path): response data})."""
    seen: list[tuple] = []
    data: dict[tuple[str, str], object] = {}

    async def handle(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else None
        seen.append((request.method, request.path, body))
        result = data.get((request.method, request.path), {})
        if isinstance(result, web.Response):
            return result
        return web.json_response({"result": "ok", "data": result})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handle)
    async with TestServer(app) as server, ClientSession() as session:
        hass_client = HassSupervisorClient(str(server.make_url("")), "token", session=session)
        yield SupervisorClient(hass_client), seen, data


async def test_reads(fake):
    client, seen, data = fake
    repo = {"slug": "abc", "source": RELAY_URL}
    app = {"slug": "abc_app", "repository": "abc"}
    data["GET", "/store/repositories"] = [repo]
    data["GET", "/addons"] = {"addons": [app]}
    data["GET", "/docker/registries"] = {"registries": {"ghcr.io": {"username": "me"}}}

    assert await client.repositories() == [repo]
    assert await client.installed_addons() == [app]
    assert await client.registries() == {"ghcr.io": {"username": "me"}}


async def test_writes(fake):
    client, seen, _ = fake
    await client.add_repository(RELAY_URL)
    await client.remove_repository("abc")
    await client.set_registry("ghcr.io", "me", "pw")
    await client.remove_registry("ghcr.io")
    assert seen == [
        ("POST", "/store/repositories", {"repository": RELAY_URL}),
        ("DELETE", "/store/repositories/abc", None),
        ("POST", "/docker/registries", {"ghcr.io": {"username": "me", "password": "pw"}}),
        ("DELETE", "/docker/registries/ghcr.io", None),
    ]


async def test_supervisor_message_is_kept(fake):
    client, _, data = fake
    data["POST", "/store/repositories"] = web.json_response(
        {"result": "error", "message": "Not a valid app repository"}, status=400
    )
    with pytest.raises(SupervisorError, match="Not a valid app repository"):
        await client.add_repository(RELAY_URL)


async def test_unexpected_data(fake):
    client, _, data = fake
    data["GET", "/store/repositories"] = {}
    data["GET", "/addons"] = []
    with pytest.raises(SupervisorError):
        await client.repositories()
    with pytest.raises(SupervisorError):
        await client.installed_addons()


async def test_unreachable():
    async with ClientSession() as session:
        client = SupervisorClient(HassSupervisorClient("http://127.0.0.1:1", "t", session=session))
        with pytest.raises(SupervisorError):
            await client.repositories()


async def test_library_without_raw_client():
    with pytest.raises(SupervisorError, match="not supported"):
        SupervisorClient(object())


async def test_long_timeout():
    """Adding a repository clones it: the library's 10 s default is too short."""
    timeouts = []

    class Raw:
        async def post(self, uri, *, json=None, timeout=None):
            timeouts.append(timeout.total)

    class Hass:
        _client = Raw()

    await SupervisorClient(Hass()).add_repository(RELAY_URL)
    assert timeouts == [300]
