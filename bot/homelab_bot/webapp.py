from __future__ import annotations

import asyncio
import hmac
import math
import secrets
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import aiohttp
from aiohttp import web

from . import __version__
from .api import optional, safe_error

WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX_HTML = WEB_DIR / "index.html"


class WebApp:
    """HTTP API and interactive SPA backend for browser & Discord Activity UI."""

    def __init__(self, bot):
        self.bot = bot
        self.sessions: dict[str, dict] = {}

    @property
    def controller(self):
        return self.bot.controller

    @property
    def cfg(self):
        return self.bot.cfg

    def _token_required(self) -> bool:
        return bool(self.cfg.get("DASHBOARD_TOKEN"))

    def _authenticate(self, request: web.Request) -> tuple[str, SimpleNamespace]:
        """Return (role, actor) or raise HTTPUnauthorized/HTTPForbidden."""
        auth = request.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.startswith("Bearer ") else ""
        if token and token in self.sessions:
            sess = self.sessions[token]
            if time.monotonic() < sess["expires"]:
                return sess["role"], SimpleNamespace(id=sess["id"], name=sess["name"])
            self.sessions.pop(token, None)

        configured = self.cfg.get("DASHBOARD_TOKEN")
        if configured:
            if not token or not hmac.compare_digest(token, configured):
                raise web.HTTPUnauthorized(
                    text='{"ok":false,"error":"Dashboard access token required"}',
                    content_type="application/json",
                )
            role = "guest" if self.cfg.get("DASHBOARD_READ_ONLY").lower() == "true" else "superuser"
            return role, SimpleNamespace(id=self.cfg.get("DISCORD_OWNER_ID"), name="Web Dashboard")

        role = "guest" if self.cfg.get("DASHBOARD_READ_ONLY").lower() == "true" else "superuser"
        return role, SimpleNamespace(id=self.cfg.get("DISCORD_OWNER_ID"), name="Web Dashboard")

    def _require_admin(self, role: str, *, superuser: bool = False):
        if superuser and role != "superuser":
            raise web.HTTPForbidden(
                text='{"ok":false,"error":"Superuser access is required"}',
                content_type="application/json",
            )
        if role not in {"admin", "superuser"}:
            raise web.HTTPForbidden(
                text='{"ok":false,"error":"Administrator access is required"}',
                content_type="application/json",
            )

    def _json(self, data, *, status=200):
        return web.json_response(
            {"ok": True, "data": data},
            status=status,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def _err(self, error, *, status=400):
        secrets_list = [
            v
            for k, v in self.cfg.values.items()
            if any(w in k for w in ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "WEBHOOK"))
        ]
        return web.json_response(
            {"ok": False, "error": safe_error(error, secrets_list)},
            status=status,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    async def index(self, _request: web.Request):
        if not INDEX_HTML.is_file():
            return web.Response(text="Dashboard UI bundle missing", status=503)
        return web.Response(
            text=INDEX_HTML.read_text(encoding="utf-8"),
            content_type="text/html",
            charset="utf-8",
            headers={
                "Cache-Control": "no-cache",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "frame-ancestors 'self' https://*.discordsays.com https://discord.com https://ptb.discord.com https://canary.discord.com"
                ),
            },
        )

    async def me(self, request: web.Request):
        authenticated = False
        role = "none"
        actor_name = ""
        try:
            role, actor = self._authenticate(request)
            authenticated = True
            actor_name = actor.name
        except web.HTTPUnauthorized:
            pass
        return self._json(
            {
                "authenticated": authenticated,
                "auth_required": self._token_required(),
                "role": role,
                "user": actor_name,
                "bot_name": self.cfg.bot_name,
                "server_name": self.cfg.get("SERVER_NAME") or "",
                "version": __version__,
                "discord_client_id": self.cfg.get("DISCORD_CLIENT_ID"),
                "activity_enabled": bool(self.cfg.get("DISCORD_CLIENT_SECRET")),
                "minecraft_enabled": self.cfg.get("MINECRAFT_BACKEND", "auto") != "none",
            }
        )

    async def discord_token(self, request: web.Request):
        """OAuth2 code exchange when launched as a Discord Embedded Activity."""
        secret = self.cfg.get("DISCORD_CLIENT_SECRET")
        if not secret:
            return self._err("Discord Activity OAuth2 is not configured on this bot", status=400)
        try:
            body = await request.json()
            code = str(body.get("code") or "").strip()
            if not code:
                raise ValueError("Missing OAuth2 code")
            async with self.bot.session.post(
                "https://discord.com/api/oauth2/token",
                data={
                    "client_id": self.cfg.get("DISCORD_CLIENT_ID"),
                    "client_secret": secret,
                    "grant_type": "authorization_code",
                    "code": code,
                },
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                tok = await resp.json()
                if resp.status >= 300 or not tok.get("access_token"):
                    raise ValueError("Discord OAuth2 token exchange failed")
            access_token = tok["access_token"]
            async with self.bot.session.get(
                "https://discord.com/api/users/@me",
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                user = await resp.json()
                if resp.status >= 300 or not user.get("id"):
                    raise ValueError("Discord user verification failed")
            fake_interaction = SimpleNamespace(
                guild_id=int(self.cfg.guild_ids[0]),
                user=SimpleNamespace(
                    id=int(user["id"]), name=user.get("username", "User"), roles=[]
                ),
            )
            role = self.controller.settings.access(fake_interaction)
            if role == "none":
                return self._err("Access is restricted to configured Discord users", status=403)
            sess_token = secrets.token_urlsafe(32)
            if len(self.sessions) > 128:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[sess_token] = {
                "id": str(user["id"]),
                "name": str(user.get("global_name") or user.get("username") or "Discord User")[:60],
                "role": role,
                "expires": time.monotonic() + 3600 * 6,
            }
            return self._json(
                {
                    "access_token": access_token,
                    "session_token": sess_token,
                    "role": role,
                    "user": self.sessions[sess_token]["name"],
                }
            )
        except (ValueError, OSError, aiohttp.ClientError) as exc:
            return self._err(exc, status=400)

    async def overview(self, request: web.Request):
        self._authenticate(request)
        try:
            channel = self.controller.settings.read()["releaseChannel"]
            status, services, media, updates, summary, host_updates = await asyncio.gather(
                self.controller.agent.get("status"),
                self.controller.agent.get("services"),
                optional(self.controller.agent.get("media"), []),
                optional(self.controller.agent.get("updates", False, channel), {}),
                optional(self.controller.agent.get("media-summary"), {}),
                optional(self.controller.agent.get("system-updates", False), {}),
            )
            issues = self.controller.ui.assessment(status, services, media, summary)
            return self._json(
                {
                    "server_name": self.controller.ui.server_label(status),
                    "bot_name": self.cfg.bot_name,
                    "version": __version__,
                    "status": status,
                    "services": services,
                    "media": media,
                    "updates": updates,
                    "host_updates": host_updates,
                    "media_summary": summary,
                    "issues": issues,
                }
            )
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    async def services(self, request: web.Request):
        role, _ = self._authenticate(request)
        try:
            policy = await optional(self.controller.agent.get("control-policy"))
            if policy and isinstance(policy.get("services"), list):
                rows = policy["services"]
                mode = policy.get("mode", "opt-out")
            else:
                rows = await self.controller.agent.get("services")
                mode = self.cfg.get("SERVICE_CONTROL_MODE", "opt-out")
            return self._json(
                {"mode": mode, "services": rows, "admin": role in {"admin", "superuser"}}
            )
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    async def service_logs(self, request: web.Request):
        role, _ = self._authenticate(request)
        try:
            self._require_admin(role)
            key = request.match_info["key"]
            lines = await self.controller.agent.logs(key)
            return self._json({"key": key, "lines": [safe_error(line) for line in lines]})
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def service_action(self, request: web.Request):
        role, actor = self._authenticate(request)
        try:
            self._require_admin(role)
            key = request.match_info["key"]
            action = request.match_info["action"]
            result = await self.controller.agent.action(key, action, actor)
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def controls_toggle(self, request: web.Request):
        role, actor = self._authenticate(request)
        try:
            self._require_admin(role)
            body = await request.json()
            key = str(body.get("key") or "")
            enabled = bool(body.get("enabled"))
            result = await self.controller.agent.post(
                "control-policy", actor, {"key": key, "enabled": enabled}
            )
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def controls_mode(self, request: web.Request):
        role, actor = self._authenticate(request)
        try:
            self._require_admin(role)
            body = await request.json()
            mode = str(body.get("mode") or "")
            if mode not in {"opt-in", "opt-out"}:
                raise ValueError("Control mode must be opt-in or opt-out")
            result = await self.controller.agent.post("control-policy", actor, {"mode": mode})
            self.controller.settings.update(serviceControlMode=mode)
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def tasks(self, request: web.Request):
        self._authenticate(request)
        try:
            refresh = request.query.get("refresh") == "1"
            return self._json(await self.controller.agent.get("tasks", refresh))
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    async def storage(self, request: web.Request):
        self._authenticate(request)
        try:
            status = await self.controller.agent.get("status")
            return self._json(
                {
                    "server_name": self.controller.ui.server_label(status),
                    "storage": status.get("storage") or [],
                    "drives": status.get("drives") or [],
                }
            )
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    async def media(self, request: web.Request):
        self._authenticate(request)
        try:
            providers, jelly, plex, host, resources, summary = await asyncio.gather(
                self.controller.agent.get("media"),
                optional(self.controller.agent.get("jellyfin"), {}),
                optional(self.controller.agent.get("plex"), {}),
                optional(self.controller.agent.get("status"), {}),
                optional(self.controller.agent.get("media-resources"), {}),
                optional(self.controller.agent.get("media-summary"), {}),
            )
            return self._json(
                {
                    "providers": providers,
                    "jellyfin": jelly,
                    "plex": plex,
                    "resources": resources,
                    "summary": summary,
                    "storage": host.get("storage") or [],
                }
            )
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    async def network(self, request: web.Request):
        self._authenticate(request)
        try:
            start = time.monotonic()
            providers, summary, connectivity, ping = await asyncio.gather(
                self.controller.agent.get("network"),
                optional(self.controller.agent.get("network-summary"), {}),
                optional(self.controller.agent.get("network-connectivity"), {}),
                optional(self.controller.agent.get("ping"), {}),
            )
            elapsed = (time.monotonic() - start) * 1000
            latency = getattr(self.bot, "latency", float("nan"))
            discord_ms = round(latency * 1000) if math.isfinite(latency) else None
            return self._json(
                {
                    "providers": providers,
                    "summary": summary,
                    "connectivity": connectivity,
                    "ping": {
                        "discord_ms": discord_ms,
                        "controller_ms": round(elapsed),
                        "gateway_ms": (ping.get("gateway") or {}).get("latency_ms"),
                    },
                }
            )
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    async def minecraft_list(self, request: web.Request):
        role, _ = self._authenticate(request)
        try:
            servers = await self.controller.minecraft.servers()
            return self._json({"servers": servers, "admin": role in {"admin", "superuser"}})
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    async def minecraft_action(self, request: web.Request):
        role, actor = self._authenticate(request)
        try:
            self._require_admin(role)
            server_id = request.match_info["id"]
            action = request.match_info["action"]
            result = await self.controller.minecraft.action(server_id, action, actor)
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def minecraft_console(self, request: web.Request):
        role, _ = self._authenticate(request)
        try:
            self._require_admin(role)
            server_id = request.match_info["id"]
            body = await request.json()
            command = str(body.get("command") or "")
            result = await self.controller.minecraft.command(server_id, command)
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def updates(self, request: web.Request):
        role, _ = self._authenticate(request)
        try:
            refresh = request.query.get("refresh") == "1"
            channel = self.controller.settings.read()["releaseChannel"]
            snapshot, host = await asyncio.gather(
                self.controller.agent.get("updates", refresh, channel),
                optional(
                    self.controller.agent.get("system-updates", refresh), {"available": False}
                ),
            )
            return self._json(
                {
                    "snapshot": snapshot,
                    "host": host,
                    "admin": role in {"admin", "superuser"},
                }
            )
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    async def updates_bot(self, request: web.Request):
        role, actor = self._authenticate(request)
        try:
            self._require_admin(role)
            body = await request.json()
            action = str(body.get("action") or "update")
            if action not in {"update", "rollback"}:
                raise ValueError("Action must be update or rollback")
            channel = self.controller.settings.read()["releaseChannel"]
            payload = {"channel": channel}
            if action == "rollback":
                payload["selected_version"] = str(body.get("selected_version") or "")
            result = await self.controller.agent.post(f"bot-release/{action}", actor, payload)
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def updates_host(self, request: web.Request):
        role, actor = self._authenticate(request)
        try:
            self._require_admin(role)
            body = await request.json()
            action = str(body.get("action") or "apply")
            if action == "reboot":
                job_id = str(body.get("job_id") or "")
                result = await self.controller.agent.post(
                    "system-updates/reboot?job_id=" + quote(job_id, safe=""), actor
                )
            elif action == "apply":
                result = await self.controller.agent.post("system-updates/apply", actor)
            else:
                raise ValueError("Unsupported host update action")
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def updates_apps(self, request: web.Request):
        role, actor = self._authenticate(request)
        try:
            self._require_admin(role)
            body = await request.json()
            app_id = str(body.get("id") or "all")
            result = await self.controller.agent.post(
                "updates/" + quote(app_id, safe=""), actor, timeout=780
            )
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def wake_list(self, request: web.Request):
        role, _ = self._authenticate(request)
        return self._json(
            {
                "favorites": self.controller.wake.favorites(),
                "admin": role in {"admin", "superuser"},
            }
        )

    async def wake_send(self, request: web.Request):
        role, _ = self._authenticate(request)
        try:
            body = await request.json()
            fav = str(body.get("favourite") or "").strip()
            mac = str(body.get("mac") or "").strip()
            broadcast = str(body.get("broadcast") or "").strip() or None
            label = str(body.get("label") or "").strip() or None
            favorites = self.controller.wake.favorites()
            if fav:
                match = next((v for k, v in favorites.items() if k.lower() == fav.lower()), None)
                if not match:
                    raise ValueError("Wake favourite was not found")
                await self.controller.wake.send(match["mac"], broadcast or match.get("broadcast"))
                return self._json({"sent": fav, "mac": match["mac"]})
            if not mac:
                raise ValueError("Provide a favourite or MAC address")
            await self.controller.wake.send(mac, broadcast)
            if label and role in {"admin", "superuser"}:
                self.controller.wake.save(label, mac, broadcast)
            return self._json({"sent": label or mac, "mac": mac})
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def settings_get(self, request: web.Request):
        role, _ = self._authenticate(request)
        try:
            self._require_admin(role)
            return self._json(
                {
                    "settings": self.controller.settings.read(),
                    "role": role,
                    "owner_id": self.cfg.get("DISCORD_OWNER_ID"),
                    "time_zone": self.cfg.get("TIME_ZONE", "UTC"),
                }
            )
        except (ValueError, OSError) as exc:
            return self._err(exc, status=403)

    async def settings_post(self, request: web.Request):
        role, _ = self._authenticate(request)
        try:
            self._require_admin(role)
            body = await request.json()
            if "releaseChannel" in body:
                channel = str(body["releaseChannel"])
                if channel not in {"stable", "beta"}:
                    raise ValueError("Invalid release channel")
                if channel == "beta":
                    self.controller.settings.update(
                        releaseChannel="beta", betaAutoUpdateConfirmed=True, autoUpdateMode="daily"
                    )
                else:
                    self.controller.settings.update(
                        releaseChannel="stable", betaAutoUpdateConfirmed=False, autoUpdateMode="off"
                    )
            if "autoUpdateMode" in body:
                mode = str(body["autoUpdateMode"])
                if mode not in {"off", "daily", "weekly", "hotfix"}:
                    raise ValueError("Invalid automatic update schedule")
                if self.controller.settings.read()["releaseChannel"] == "beta" and mode != "daily":
                    raise ValueError("Beta requires daily automatic updates")
                self.controller.settings.update(autoUpdateMode=mode)
            if "identityAction" in body:
                self._require_admin(role, superuser=True)
                kind = str(body.get("kind") or "")
                user_id = str(body.get("userId") or "").strip()
                remove = body["identityAction"] == "remove"
                self.controller.settings.identity(kind, user_id, remove=remove)
            return self._json({"settings": self.controller.settings.read()})
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def maintenance_action(self, request: web.Request):
        role, actor = self._authenticate(request)
        try:
            body = await request.json()
            action = str(body.get("action") or "")
            self._require_admin(role, superuser=action == "fix-fresh")
            endpoints = {
                "restart": "bot-release/restart",
                "reset": "settings/reset",
                "restore": "settings/restore",
                "fix-preserve": "bot-release/repair",
                "fix-fresh": "bot-release/repair",
            }
            if action not in endpoints:
                raise ValueError("Unsupported maintenance action")
            result = await self.controller.agent.post(
                endpoints[action],
                actor,
                {"fresh": action == "fix-fresh"} if action.startswith("fix-") else None,
            )
            return self._json(result)
        except (ValueError, OSError) as exc:
            return self._err(exc, status=400)

    async def audit(self, request: web.Request):
        self._authenticate(request)
        try:
            events = await self.controller.agent.get("audit")
            return self._json({"events": events[-50:][::-1]})
        except (ValueError, OSError) as exc:
            return self._err(exc, status=502)

    def mount(self, app: web.Application) -> None:
        app.router.add_get("/", self.index)
        app.router.add_get("/api/me", self.me)
        app.router.add_post("/api/discord/token", self.discord_token)
        app.router.add_get("/api/overview", self.overview)
        app.router.add_get("/api/services", self.services)
        app.router.add_get("/api/services/{key}/logs", self.service_logs)
        app.router.add_post("/api/services/{key}/{action}", self.service_action)
        app.router.add_post("/api/controls/toggle", self.controls_toggle)
        app.router.add_post("/api/controls/mode", self.controls_mode)
        app.router.add_get("/api/tasks", self.tasks)
        app.router.add_get("/api/storage", self.storage)
        app.router.add_get("/api/media", self.media)
        app.router.add_get("/api/network", self.network)
        app.router.add_get("/api/minecraft", self.minecraft_list)
        app.router.add_post("/api/minecraft/{id}/{action}", self.minecraft_action)
        app.router.add_post("/api/minecraft/{id}/console", self.minecraft_console)
        app.router.add_get("/api/updates", self.updates)
        app.router.add_post("/api/updates/bot", self.updates_bot)
        app.router.add_post("/api/updates/host", self.updates_host)
        app.router.add_post("/api/updates/apps", self.updates_apps)
        app.router.add_get("/api/wake", self.wake_list)
        app.router.add_post("/api/wake", self.wake_send)
        app.router.add_get("/api/settings", self.settings_get)
        app.router.add_post("/api/settings", self.settings_post)
        app.router.add_post("/api/maintenance", self.maintenance_action)
        app.router.add_get("/api/audit", self.audit)
