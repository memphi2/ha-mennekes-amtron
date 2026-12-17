"""The service's operations, independent of how a caller reaches them.

The HTTP API and a caller in the same process both dispatch here, so a command
has one behavior and one error mapping whichever way it arrives.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .client_errors import AmtronBusError, AmtronRateLimitedError
from .errors import DeviceError, DeviceValidationError
from .meter_log import moment
from .notice import FailureNotice
from .service_runtime import ModbusService

Reply = tuple[int, dict[str, Any]]
_UNAVAILABLE: Reply = (503, {"error": "service_unavailable"})


class _NotFoundError(Exception):
    """The service has no such operation."""


class ServiceBusyError(Exception):
    """Too many callers already wait for the bus."""


class ServiceApi:
    """Versioned operations: commands and passive reads, no register writes."""

    def __init__(self, service: ModbusService) -> None:
        self._fault_notice = FailureNotice(logging.getLogger(__name__), "Service")
        self._service = service
        self._bus_requests = asyncio.Semaphore(8)

    @property
    def service(self) -> ModbusService:
        return self._service

    async def dispatch(self, method: str, path: str, payload: object = None) -> Reply:
        """Answer one request with a status and a JSON object, as HTTP would."""
        try:
            body = await self._route(method, path, payload)
        except _NotFoundError:
            return 404, {"error": "not_found"}
        except DeviceError as err:
            return 409, {
                "error": err.translation_key,
                "placeholders": err.translation_placeholders,
                "validation": isinstance(err, DeviceValidationError),
            }
        except (ValueError, TypeError, RecursionError):
            return 400, {"error": "invalid_request"}
        except AmtronRateLimitedError as err:
            # Refused before anything was written, to keep a write interval:
            # a refusal like any other, not a lost wallbox or service.
            return 409, {
                "error": "write_rate_limited",
                "placeholders": {"seconds": f"{err.retry_after:.0f}"},
                "validation": True,
            }
        except (AmtronBusError, OSError, ServiceBusyError):
            return _UNAVAILABLE
        except Exception as err:  # noqa: BLE001 - keep internal errors out of both transports
            self._fault_notice.failed("request failed unexpectedly", type(err).__name__, level=logging.ERROR, exc_info=True)
            return 500, {"error": "internal_error"}
        self._fault_notice.recovered("requests are answered again")
        return 200, body

    async def _route(self, method: str, path: str, payload: object) -> dict[str, Any]:
        service = self._service
        if (method, path) == ("GET", "/v1/state"):
            return await service.stable_snapshot(patient=True)
        if (method, path) == ("GET", "/v1/diagnostics"):
            # Passive RAM snapshot: no serial reads, writes or file access.
            return {
                "write_transactions": service.client.write_trace.snapshot(),
                "runtime_events": service.diagnostics.timeline.snapshot(),
            }
        if method != "POST" or path not in POSTS:
            raise _NotFoundError(path)
        if not isinstance(payload, dict):
            raise ValueError("expected an object")
        if path == "/v1/energy":
            # From the meter log in memory: no bus access.
            if set(payload) != {"start", "end"}:
                raise ValueError("invalid energy span")
            return {"energy_kwh": service.charge_meter.log.energy_between(
                moment(payload["start"]), moment(payload["end"]),
            )}
        if path == "/v1/soc-goal/reserve":
            if payload != {}:
                raise ValueError("invalid percentage-goal reservation")
            return {"token": service.soc_transactions.reserve()}
        if path == "/v1/soc-goal/resolve":
            if set(payload) != {"token"}:
                raise ValueError("invalid percentage-goal resolution")
            return await service.soc_transactions.resolve(payload["token"])
        if path == "/v1/settings":
            # Stored in the app options, no bus access.
            if set(payload) != {"changes"}:
                raise ValueError("invalid settings change")
            await service.save_settings(payload["changes"])
            # The next state poll shows the values; no wait for a command here.
            return {"saved": True}
        if self._bus_requests.locked():
            raise ServiceBusyError
        if path == "/v1/soc-goal/commit":
            return await service.soc_transactions.commit(payload, gate=self._bus_requests)
        async with self._bus_requests:
            if path == "/v1/command":
                return await service.command(payload)
            return await service.read(payload)


# Every operation there is; the web server registers exactly these.
GETS = ("/v1/state", "/v1/diagnostics")
POSTS = (
    "/v1/command", "/v1/read", "/v1/energy", "/v1/soc-goal/reserve",
    "/v1/soc-goal/commit", "/v1/soc-goal/resolve", "/v1/settings",
)
