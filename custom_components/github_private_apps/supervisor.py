"""Minimal Supervisor API client.

Wraps the client Home Assistant Core provides (hassio.get_supervisor_client),
which picks the right transport: the Supervisor's Unix socket on recent
releases, the network on older ones. Calling the Supervisor directly with
SUPERVISOR_TOKEN is deprecated and stops working in Home Assistant 2027.6.
"""

from __future__ import annotations

from typing import Any

import aiohasupervisor
from aiohttp import ClientTimeout

# Adding a repository clones it: the library's default (10 s) is too short.
_TIMEOUT = ClientTimeout(total=300)


class SupervisorError(Exception):
    """Supervisor API call failed."""


class SupervisorClient:
    """Calls the few Supervisor endpoints this integration needs."""

    def __init__(self, client: aiohasupervisor.SupervisorClient) -> None:
        # The public methods cover neither /docker/registries nor a custom
        # timeout, so use the raw request client they are all built on.
        raw = getattr(client, "_client", None)
        if raw is None:
            raise SupervisorError("This aiohasupervisor version is not supported")
        self._client = raw

    async def _call(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        kwargs = {} if payload is None else {"json": payload}
        try:
            response = await getattr(self._client, method)(path, timeout=_TIMEOUT, **kwargs)
        except aiohasupervisor.SupervisorError as err:
            message = str(err.args[0]) if err.args and err.args[0] else type(err).__name__
            raise SupervisorError(f"{method.upper()} /{path} failed: {message}") from err
        return response.data if method == "get" else None

    async def _get_dict(self, path: str) -> dict[str, Any]:
        data = await self._call("get", path)
        if not isinstance(data, dict):
            raise SupervisorError(f"GET /{path} returned no data")
        return data

    async def repositories(self) -> list[dict[str, Any]]:
        """Return store repositories (slug, source, name...)."""
        data = await self._call("get", "store/repositories")
        if not isinstance(data, list):
            raise SupervisorError("GET /store/repositories returned no list")
        return [repo for repo in data if isinstance(repo, dict)]

    async def add_repository(self, url: str) -> None:
        """Add a repository to the store (clones it)."""
        await self._call("post", "store/repositories", {"repository": url})

    async def remove_repository(self, slug: str) -> None:
        """Remove a repository from the store."""
        await self._call("delete", f"store/repositories/{slug}")

    async def installed_addons(self) -> list[dict[str, Any]]:
        """Return installed apps (each has 'slug' and 'repository')."""
        addons = (await self._get_dict("addons")).get("addons") or []
        return [a for a in addons if isinstance(a, dict)]

    async def registries(self) -> dict[str, dict[str, Any]]:
        """Return configured registries {host: {username}}."""
        data = await self._get_dict("docker/registries")
        registries = data.get("registries", data)
        if not isinstance(registries, dict):
            raise SupervisorError("GET /docker/registries returned no registries")
        return {host: cred for host, cred in registries.items() if isinstance(cred, dict)}

    async def set_registry(self, host: str, username: str, password: str) -> None:
        """Add or replace a registry credential."""
        await self._call(
            "post",
            "docker/registries",
            {host: {"username": username, "password": password}},
        )

    async def remove_registry(self, host: str) -> None:
        """Remove a registry credential."""
        await self._call("delete", f"docker/registries/{host}")
