"""Service console behind the existing Supervisor-peer and admin boundary."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from aiohttp import ClientError, web

from .app_settings import (
    SETTINGS_ASSETS,
    AppSettings,
    SettingsError,
    create_settings_app,
    serve_asset,
)
from .client_errors import AmtronBusError, AmtronRateLimitedError
from .errors import DeviceError, DeviceValidationError
from .runtime_settings import HOME_ASSISTANT_FIELDS, runtime_candidate, runtime_preview
from .service_config import ServerConfig

if TYPE_CHECKING:
    from .service_runtime import ModbusService

CONSOLE_ASSETS = {
    "/charging": ("app_charging.html", "text/html"),
    "/app_charging.js": ("app_charging.js", "text/javascript"),
    "/registers": ("app_registers.html", "text/html"),
    "/runtime": ("app_runtime.html", "text/html"),
    "/app_runtime.js": ("app_runtime.js", "text/javascript"),
    "/app_registers.js": ("app_registers.js", "text/javascript"),
}

APP_ASSETS = SETTINGS_ASSETS | CONSOLE_ASSETS

# Refusals decided before the requested change, each with its own app hint.
# Everything else, e.g. a lost write or storage error, stays uncertain.
# Below the eight seconds after which the pages give up on a read.
_READ_SECONDS = 5.0
_REFUSALS = frozenset({
    "soc_goal_source_changed", "soc_goal_limit_unavailable", "read_only_mode",
    "guest_start_not_permitted", "guest_deadline_expired", "time_limit_reached",
    "energy_goal_stop_active", "guest_confirmation_required",
    "energy_goal_invalid", "soc_goal_invalid",
    "energy_goal_unavailable", "cost_goal_invalid", "cost_goal_price_unknown",
    "energy_goal_not_supported", "target_time_not_future", "write_rate_limited",
    "device_identity_changed",
})


class ServiceConsole(AppSettings):
    """Admin-only operations on the running service, next to the app settings.

    Reuses authorization, optimistic revisions and uncertain-save fencing; only
    explicitly registered routes extend the configuration surface.
    """

    def __init__(self, supervisor_token: str, service_token: str, *, service: ModbusService | None, **kwargs: Any) -> None:
        super().__init__(supervisor_token, service_token, **kwargs)
        self.service = service
        # This is an internal credential, never projected into any response.
        # Keep validation independent from changes to Supervisor's stored token.
        self._runtime_token = service_token

    def _configured_service(self) -> ModbusService:
        if self.service is None:
            raise SettingsError("service_not_configured", 503)
        return self.service

    def _saved_config(self, options: dict[str, Any]) -> ServerConfig:
        try:
            return ServerConfig.from_dict({**options, "token": self._runtime_token})
        except ValueError as err:
            raise SettingsError("runtime_settings_invalid") from err

    async def read_runtime(self, request: web.Request) -> web.Response:
        user = await self._authorize(request)
        if request.query:
            raise SettingsError("invalid_request")
        service = self._configured_service()
        options = await self._options()
        saved = self._saved_config(options)
        return web.json_response({
            "schema": 1, **runtime_preview(service.config, saved, saved),
            "revision": self._revision(options), "csrf": self._digest("csrf", user),
            "write_blocked": self._options_write_uncertain,
        })

    async def save_runtime(self, request: web.Request) -> web.Response:
        _, payload = await self._edit_request(request)
        # A page always names the options it showed; only HA saves without.
        if request.query or payload.keys() != {"revision", "changes"} or not isinstance(payload["revision"], str):
            raise SettingsError("invalid_request")
        return web.json_response(await self._save_runtime(payload["changes"], revision=payload["revision"]))

    async def save_runtime_settings(self, changes: object) -> None:
        """Home Assistant's way in: only its own fields, stored and applied as on the page."""
        if not isinstance(changes, dict) or not changes or changes.keys() - HOME_ASSISTANT_FIELDS:
            # The cap and the write interval stay with an administrator.
            raise DeviceValidationError("runtime_settings_invalid")
        if self._lock.locked():
            # Another save or an adapter change runs; HA must not wait past its timeout.
            raise DeviceError("busy")
        try:
            await self._save_runtime(changes, revision=None)
        except SettingsError as err:
            if err.key == "runtime_settings_invalid":
                raise DeviceValidationError(err.key) from err
            raise DeviceError(err.key) from err
        except (ClientError, TimeoutError, OSError) as err:
            # Supervisor did not answer before anything was stored; a failed
            # write itself is reported as options_save_uncertain.
            raise DeviceError("supervisor_unavailable") from err

    async def _save_runtime(self, changes: object, *, revision: str | None) -> dict[str, Any]:
        """Validate, store in the app options and apply at once, in one step.

        The page names the options it has shown and applies every saved
        value. Home Assistant passes no revision and applies only its own
        fields; other values saved meanwhile wait, as the page shows them.
        """
        service = self._configured_service()
        async with self._lock:
            if self._options_write_uncertain:
                raise SettingsError("options_save_uncertain", 503)
            options = await self._options()
            if revision is not None:
                self._check_revision(revision, options)
            original = self._saved_config(options)
            try:
                updated, candidate = runtime_candidate(options, changes, token=self._runtime_token)
            except ValueError as err:
                raise SettingsError("runtime_settings_invalid") from err
            if revision is None and isinstance(changes, dict):
                candidate = replace(service.config, **{key: getattr(candidate, key) for key in changes})
            changed = runtime_preview(service.config, original, candidate)["changes"]
            # Native Supervisor edits do not share this process's lock.
            if await self._options() != options:
                raise SettingsError("settings_changed", 409)
            await self._persist_options(options, updated, "options_save_uncertain")
            try:
                async with asyncio.timeout(2):
                    await service.apply_runtime_settings(candidate)
            except (TimeoutError, DeviceError) as err:
                # Saved state may already be durable. Report uncertainty rather
                # than rolling back over another administrator's newer changes.
                raise SettingsError("runtime_apply_pending", 503) from err
            saved = self._saved_config(updated)
            return {
                "schema": 1, **runtime_preview(service.config, saved, saved),
                "changes": changed, "saved_ok": True, "revision": self._revision(updated),
            }

    async def read_registers(self, request: web.Request) -> web.Response:
        await self._authorize(request)
        if request.query:
            raise SettingsError("invalid_request")
        service = self.service
        if service is None:
            raise SettingsError("service_not_configured", 503)
        try:
            async with asyncio.timeout(_READ_SECONDS):
                state = await service.stable_snapshot()
        except TimeoutError as err:
            raise SettingsError("busy", 503) from err
        data = service.register_monitor.snapshot(
            layout=service.identity.layout_version if service.control is not None else None,
            available=state["available"], scan_interval=service.config.scan_interval,
            measurement_interval=service.config.measurement_interval,
            idle=service.data.fresh("evse_state") == 1,
        )
        return web.json_response(data)

    def _choices(self) -> dict[str, Any]:
        service = self._configured_service()
        control = service.control
        if control is None:
            raise SettingsError("service_not_configured", 503)
        departure = getattr(service, "departure", None)
        plan = departure.snapshot() if departure is not None and departure.ready else None
        runner = control.goal_controller
        return {
            "schema": 1, "read_only": control.read_only,
            "revision": service.choice_revision,
            "guest_revision": service.guest.revision,
            "guest_active": service.guest.active,
            # Also a paused guest: the car's own targets do not apply to it.
            "guest_mode": service.guest.mode,
            "energy": {"target": control.energy_goal.target_kwh, "status": control.energy_goal.status},
            # An amount of money carried by the energy target, and the last
            # price Home Assistant reported (none without charging costs).
            "cost": None if (cost := control.energy_goal.cost) is None else {
                "amount": cost.amount, "spent": control.energy_goal.cost_spent, "price": cost.price,
            },
            "cost_price": None if runner is None else runner.price,
            # Home Assistant's currency; unknown until it reported a price.
            "cost_currency": None if runner is None else runner.currency,
            # When Home Assistant last reported the price, alone or with an
            # amount.
            "cost_price_at": None if runner is None or runner.price_at is None else runner.price_at.isoformat(),
            "guest_confirmation_required": service.guest.restore_pending,
            "soc": {
                "configured": control.soc_goal.source is not None,
                "target": control.soc_goal.target_percent,
                "maximum": control.soc_goal.maximum_percent,
                "maximum_required": service.soc_choice.maximum_required,
                "status": control.soc_goal.status,
                # Whether the car reported its level lately; an older one
                # judges no target.
                "level_known": service.soc_choice.level(control) is not None,
            },
            "departure": None if plan is None or departure is None else {
                "revision": departure.choice_revision,
                "configured": True,
                "deadline": plan["trip"]["deadline"], "status": plan["status"],
                "planned_start": plan["planned_start"],
                "storage_error": departure.storage_error,
            },
        }

    async def read_charging(self, request: web.Request) -> web.Response:
        user = await self._authorize(request)
        if request.query:
            raise SettingsError("invalid_request")
        service = self._configured_service()
        try:
            # A read that waits for a long command holds one of the two
            # request slots, also after the page gave up on it.
            async with asyncio.timeout(_READ_SECONDS):
                await service.stable_snapshot()
        except TimeoutError as err:
            raise SettingsError("busy", 503) from err
        return web.json_response({**self._choices(), "csrf": self._digest("csrf", user)})

    async def save_charging(self, request: web.Request) -> web.Response:
        user, payload = await self._edit_request(request)
        if request.query or payload.keys() != {"action", "value", "revision", "confirm"} or payload["confirm"] is not True:
            raise SettingsError("invalid_request")
        service = self._configured_service()
        if not isinstance(payload["revision"], str):
            raise SettingsError("invalid_request")
        action, value, revision = payload["action"], payload["value"], payload["revision"]
        if isinstance(action, str) and action in ("guest", "pause") and value is not True:
            # A start or a pause must be explicit.
            raise SettingsError("invalid_request")
        commands: dict[str, dict[str, Any]] = {
            "energy": {"command": "energy_goal", "value": value, "expected_choice_revision": revision},
            "soc": {"command": "soc_goal_choice", "value": value, "expected_choice_revision": revision},
            "cost": {"command": "cost_goal", "value": value, "expected_choice_revision": revision},
            "guest": {"command": "guest_start", "expected_guest_revision": revision},
            "pause": {"command": "pause"},
            "departure": {"command": "departure_choice", "deadline": value, "revision": revision},
        }
        if not isinstance(action, str) or action not in commands:
            raise SettingsError("invalid_request")
        try:
            # The same command, checks and answer as for every other caller.
            await service.command({
                **commands[action], "origin": "app", "expected_serial_number": service.identity.serial_number,
            })
        except DeviceError as err:
            # Codes only; never expose source IDs, credentials or arbitrary errors.
            code = str(err)
            # An applied guest start fails as guest_start_uncertain, no refusal.
            safe = code if code in _REFUSALS else "charging_save_uncertain"
            raise SettingsError(safe, 409) from err
        except (ValueError, TypeError, OverflowError) as err:
            raise SettingsError("invalid_request") from err
        except AmtronRateLimitedError as err:
            # Refused before anything was written: it has to wait itself.
            # That holds for a guest start, too; the queue refuses a command
            # of several steps before its first write.
            raise SettingsError("write_rate_limited", 409) from err
        except (AmtronBusError, OSError) as err:
            # The wallbox or the disk failed after the command went out.
            raise SettingsError("charging_save_uncertain", 503) from err
        return web.json_response({**self._choices(), "csrf": self._digest("csrf", user)})


def add_console_asset_routes(app: web.Application) -> None:
    """Static assets inherit the caller's middleware; never create a public port."""
    async def asset(request: web.Request) -> web.Response:
        return await serve_asset(request, CONSOLE_ASSETS)

    for path in CONSOLE_ASSETS:
        app.router.add_get(path, asset)


def create_console_app(settings: ServiceConsole) -> web.Application:
    app = create_settings_app(settings)
    add_console_asset_routes(app)
    app.router.add_get("/api/registers", settings.read_registers)
    app.router.add_get("/api/runtime", settings.read_runtime)
    app.router.add_post("/api/runtime", settings.save_runtime)
    app.router.add_get("/api/charging", settings.read_charging)
    app.router.add_post("/api/charging", settings.save_charging)
    return app
