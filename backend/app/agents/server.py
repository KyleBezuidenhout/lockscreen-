"""Serves the tools and the sign-in on the public app. Off until PUBLIC_BASE_URL is an https address."""
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI
from mcp.server import MCPServer
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..auth import client_ip, throttle
from ..config import get_settings
from .oauth import OFFLINE, SCOPE, Provider, mcp_url
from .tools import GUIDE, add_to

# New sign-ins from one address in 15 minutes. Claude and ChatGPT share addresses between many people.
LIMITS = {"/register": 100, "/authorize": 300, "/token": 1000}
PATHS = ("/mcp", "/authorize", "/token", "/register", "/revoke", "/.well-known/oauth-authorization-server",
         "/.well-known/oauth-protected-resource/mcp")


def build() -> MCPServer:
    base = get_settings().public_https_base
    server = MCPServer(
        "Superwave Passes", title="Superwave Passes", instructions=GUIDE, auth_server_provider=Provider(),
        auth=AuthSettings(issuer_url=base, resource_server_url=mcp_url(), required_scopes=[SCOPE],
                          scopes_supported=[SCOPE], validate_token_resource=True,
                          client_registration_options=ClientRegistrationOptions(
                              enabled=True, valid_scopes=[SCOPE, OFFLINE], default_scopes=[SCOPE, OFFLINE]),
                          revocation_options=RevocationOptions(enabled=True)))
    add_to(server)
    return server


class Agents:
    """The library's app can only be started once, so each start of ours builds a new one."""

    def __init__(self):
        self.app = None

    @asynccontextmanager
    async def running(self):
        base = get_settings().public_https_base
        if base is None:
            yield
            return
        server = build()
        self.app = server.streamable_http_app(
            stateless_http=True, json_response=True, max_request_body_size=8 * 1024 * 1024,
            transport_security=TransportSecuritySettings(
                allowed_hosts=[urlparse(base).netloc],
                allowed_origins=[base, "https://claude.ai", "https://chatgpt.com"]))
        try:
            async with server.session_manager.run():
                yield
        finally:
            self.app = None

    async def __call__(self, scope, receive, send):
        if self.app is None:
            raise HTTPException(404)
        path = scope["path"]
        if path in LIMITS:
            try:
                throttle(f"agents{path}:{client_ip(Request(scope))}", LIMITS[path])
            except HTTPException as exc:
                return await JSONResponse({"error": "temporarily_unavailable", "error_description": exc.detail},
                                          exc.status_code)(scope, receive, send)
        await self.app(scope, receive, send)


def attach(app: FastAPI, agents: Agents) -> None:
    app.router.routes.extend(Route(p, endpoint=agents) for p in PATHS)
