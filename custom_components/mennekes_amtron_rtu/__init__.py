"""The MENNEKES AMTRON integration.

This module is a thin facade: it assembles the runtime data of one config
entry and tears it down again. Every rule about the device lives in the
focused modules next to it.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from copy import deepcopy

from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
    ConfigEntryState,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.update_coordinator import UpdateFailed

from . import vehicle_lifecycle, vehicle_setup
from .blueprint_installer import async_install_blueprints
from .charge_watch import ChargeWatch
from .charging_cost_const import (
    CONF_CHARGING_COST_SOURCE,
    CONF_CHARGING_NETWORK_TARIFF,
    COST_SOURCE_DISABLED,
)
from .const import (
    CONF_MINIMAL_DIAGNOSTICS,
    CONF_RELEASE_OFF_ON_UNPLUG,
    CONF_SCAN_INTERVAL_SECONDS,
    CONF_SERIAL_NUMBER,
    DEFAULT_SCAN_INTERVAL_SECONDS,
)
from .coordinator import ServiceCoordinator
from .cost_goal import CostGoalObserver
from .cost_observer import ChargingCostObserver, LastChargingCost
from .data import (
    RELOAD_HANDOFFS,
    MennekesAmtronRuntimeData,
    RuntimeHandoff,
    WallboxData,
)
from .departure_const import departure_is_enabled
from .device.client_errors import AmtronBusError, AmtronIdentityError
from .device.const import DOMAIN
from .device.errors import DeviceError
from .device.notice import FailureNotice
from .device.waveshare_auth import WaveshareAuthenticationRejectedError
from .embedded import (
    EmbeddedService,
    async_acquire,
    async_forget,
    async_leave,
    async_release,
    async_release_unless_retried,
    mark_reloading,
)
from .entry_types import MennekesAmtronConfigEntry
from .guest_charging import GuestCharging
from .loss_store import LossStore, async_prune_profile_losses
from .model_store import (
    ModelStore,
)
from .options_flow import control_mode_is_master
from .plug_charge import PlugChargeObserver, plug_charge_policy
from .repairs import async_check_repairs, async_setup_repairs
from .service_client import (
    CONF_SERVER_TOKEN,
    CONF_SERVER_URL,
    ServiceClient,
    server_url,
)
from .service_control import ServiceControl, ServiceHeartbeat
from .service_errors import ServiceConnectionError
from .service_transport import HttpTransport, ServiceTransport
from .services import async_setup_services
from .vehicle_binding import VehicleBinding, VehicleBindingStore
from .vehicle_detection import (
    VehicleDetectionObserver,
    automatic_selection_available,
    prepare_vehicle_selection,
    vehicle_selection_matches,
)
from .vehicle_features import LOSS, vehicle_features
from .vehicle_phases import VehiclePhaseStore
from .vehicle_profiles import (
    CONF_VEHICLE_AUTO_SELECTION,
    CONF_VEHICLE_PROFILE_ID,
    CONF_VEHICLE_PROFILES,
    CONF_VIRTUAL_PLUG_CHARGE,
    profiles,
    vehicle_options,
    vehicle_soc_is_configured,
    without_selection,
)
from .vehicle_targets import VehicleTargetStore
from .vehicle_trips import VehicleTripStore

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
_LOGGER = logging.getLogger(__name__)

READ_PLATFORMS = (Platform.SENSOR, Platform.BINARY_SENSOR, Platform.EVENT)
CONTROL_PLATFORMS = (
    Platform.NUMBER,
    Platform.DATETIME,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.BUTTON,
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions."""

    async_setup_services(hass)
    await async_install_blueprints(hass)

    @callback
    def entry_changed(change: ConfigEntryChange, entry: ConfigEntry) -> None:
        # A disabled entry can fix nothing, also one that never finished its
        # setup and is therefore never unloaded; a reload keeps its repairs.
        if entry.domain == DOMAIN and entry.disabled_by is not None:
            _delete_issues(hass, entry)

    async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, entry_changed)
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry
) -> bool:
    """Set up one wallbox from a config entry."""

    # The preceding runtime is already unloaded. Clear a deliberately disabled
    # trip before connecting, including when the service is currently offline.
    # A failed optional cleanup leaves wallbox control available but cannot
    # restore the old trip, even if the feature has since been re-enabled.
    prepare_vehicle_selection(hass, entry)
    options = vehicle_options(entry.options)

    def validate_vehicle_selection() -> None:
        if not vehicle_selection_matches(hass, entry, options.get(CONF_VEHICLE_PROFILE_ID)):
            prepare_vehicle_selection(hass, entry)
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="vehicle_selection_changed",
            )

    if CONF_VEHICLE_PROFILES in entry.options:
        catalog = profiles(entry.options)
        raw_catalog = entry.options.get(CONF_VEHICLE_PROFILES)
        if isinstance(raw_catalog, dict) and len(catalog) == len(raw_catalog):
            try:
                await async_prune_profile_losses(hass, entry.entry_id, catalog)
            except OSError:
                _LOGGER.warning("Charging loss: deleted vehicle storage not removed; cleanup retries on setup")
    remote = CONF_SERVER_URL in entry.data
    expected_serial = _entry_serial_binding(entry)
    handoff = hass.data.get(RELOAD_HANDOFFS, {}).get(entry.entry_id)
    client: ServiceClient | None = None
    credentials_rejected: Callable[[], bool] | None = None
    host: EmbeddedService | None = None
    connected = False
    try:
        if remote:
            transport: ServiceTransport = HttpTransport(
                async_get_clientsession(hass),
                server_url(str(entry.data[CONF_SERVER_URL])),
                str(entry.data[CONF_SERVER_TOKEN]),
            )
            # An entry that was direct until now must give up the bus first.
            await async_release(hass, entry.entry_id, force=True)
        else:
            host = await async_acquire(hass, entry, expected_serial)
            transport = host.transport
            credentials_rejected = host.credentials_rejected
        client = ServiceClient(transport=transport)
        client.bind_identity(expected_serial)
        await client.async_connect()
        identity = client.identity
        if expected_serial is not None and identity.serial_number != expected_serial:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="device_identity_changed"
            )
        # An entry without a saved serial binds to the wallbox it just read.
        client.bind_identity(identity.serial_number)
        connected = True
        if remote:
            # The app is the right one and answers: what the entry's own
            # service saved is not the app's state. Until then it is kept for
            # a way back.
            await async_leave(hass, entry.entry_id)
        await _async_hand_over_unplug_rule(client, entry, controls=remote or control_mode_is_master(dict(entry.options)))
        validate_vehicle_selection()
    except BaseException as err:
        if client is not None:
            await client.async_close()
        if not remote:
            await _async_release_after_failure(hass, entry, err, healthy=connected)
        if isinstance(err, AmtronIdentityError):
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="device_identity_changed"
            ) from err
        if isinstance(err, WaveshareAuthenticationRejectedError):
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="gateway_authentication_failed"
            ) from err
        if isinstance(err, ServiceConnectionError) and err.reason == "service_auth_failed":
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="service_auth_failed"
            ) from err
        if isinstance(err, ServiceConnectionError) and err.reason == "service_identity_changed":
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="device_identity_changed"
            ) from err
        if isinstance(err, ServiceConnectionError) and err.reason == "service_version_mismatch":
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="service_version_mismatch"
            ) from err
        if isinstance(err, (AmtronBusError, DeviceError, OSError, TimeoutError, ValueError)):
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN, translation_key="connection_unavailable",
                translation_placeholders={"error": str(err)},
            ) from err
        raise

    coordinator = ServiceCoordinator(
        hass, entry, client=client,
        # The embedded service says when it has polled; the timer only covers
        # a poll that never reports.
        scan_interval=_scan_interval(entry) * (1 if host is None else 2),
        credentials_rejected=credentials_rejected,
    )
    if host is not None:
        push: asyncio.Task[None] | None = None

        def polled() -> None:
            nonlocal push
            # The service outlives a reload; a runtime being taken down or
            # not yet up fetches nothing.
            if (
                entry.state is ConfigEntryState.LOADED
                and getattr(getattr(entry, "runtime_data", None), "coordinator", None) is coordinator
                and (push is None or push.done())
            ):
                # The entry's own: an unload cancels a fetch still under way.
                push = entry.async_create_background_task(
                    hass, coordinator.async_refresh(), "amtron_state_push",
                )

        entry.async_on_unload(host.async_on_polled(polled))

    def notify_pending() -> None:
        # Cancelling queued work or changing a goal is not a successful poll.
        # Notify entities without clearing a connection failure or reading the bus.
        if coordinator.data is not None:
            coordinator.data.service_control = deepcopy(
                client.snapshot.get("control", coordinator.data.service_control)
            )
            coordinator.data.pending_change_until = control.pending_until
        coordinator.async_update_listeners()

    control = ServiceControl(
        client,
        state=coordinator.current_data,
        request_refresh=coordinator.async_refresh,
        notify_pending=notify_pending,
    )
    guest = GuestCharging(client, coordinator.async_refresh)
    entry.runtime_data = MennekesAmtronRuntimeData(
        client=client,
        coordinator=coordinator,
        control=control,
        guest=guest,
        identity=identity,
        entry_data=dict(entry.data),
        controls=remote or control_mode_is_master(dict(entry.options)),
    )
    # Whether a failure below is something other than a silent wallbox.
    wallbox_answers = True
    try:
        # A reconnect is only a gap; the service's presence rule judges it.
        if handoff is not None and handoff.identity != identity:
            await handoff.async_close()
        entry.runtime_data.charge_watch = ChargeWatch(hass, entry)
        entry.runtime_data.charge_watch_unsubscribe = entry.runtime_data.charge_watch.start()
        validate_vehicle_selection()
        # Configure the gate before starting heartbeat/recovery. The app owns
        # the previous grant; an unchanged policy survives this HA reload.
        plug_enabled = entry.options.get(CONF_VIRTUAL_PLUG_CHARGE) is True
        if plug_enabled and control.read_only:
            # Enabling needs write access; retrying setup would never get it.
            # The gate keeps its last state until writing is allowed again.
            _LOGGER.warning("Plug & Charge: not applied while the wallbox is read-only")
        elif not vehicle_setup.service_intent_rejected(client) and (plug_enabled or (
            CONF_VIRTUAL_PLUG_CHARGE in entry.options
            and control.plug_charge.get("enabled") is True
        )):
            try:
                await control.async_configure_plug_charge(
                    plug_enabled, policy=plug_charge_policy(entry.options),
                )
            except (AmtronBusError, HomeAssistantError) as err:
                vehicle_setup.raise_optional_setup_error(client, err, "plug_charge_unavailable")
        if entry.runtime_data.controls and not vehicle_setup.service_intent_rejected(client):
            entry.runtime_data.plug_charge = PlugChargeObserver(hass, entry)
        await vehicle_setup.async_retain_trips(hass, entry)
        await vehicle_setup.async_cancel_old_trip(hass, entry)
        await vehicle_setup.async_forget_profiles(hass, entry)
        cost_enabled = entry.options.get(CONF_CHARGING_COST_SOURCE, COST_SOURCE_DISABLED) != COST_SOURCE_DISABLED
        if _estimates_enabled(entry):
            if cost_enabled:
                retained_cost = handoff.charging_cost if handoff is not None else None
                if handoff is not None and retained_cost is not None and retained_cost.retain_for_reload(entry):
                    retained_cost.rebind(entry)
                    entry.runtime_data.charging_cost = retained_cost
                    handoff.charging_cost = None
                else:
                    if handoff is not None and retained_cost is not None:
                        await retained_cost.async_stop()
                        handoff.charging_cost = None
                    entry.runtime_data.charging_cost = ChargingCostObserver(hass, entry)
                    await entry.runtime_data.charging_cost.async_start()
                if entry.runtime_data.controls:
                    entry.runtime_data.cost_goal = CostGoalObserver(hass, entry)

            # Failed polls arrive as None. A reconnect re-checks the wallbox
            # identity; the service judges continuity, costs follow it.
            async def observe_estimates(data: WallboxData | None) -> None:
                if entry.runtime_data.charging_cost is not None:
                    await entry.runtime_data.charging_cost.async_observe(data)
                if entry.runtime_data.cost_goal is not None:
                    await entry.runtime_data.cost_goal.async_observe(data)

            coordinator.observe_estimates = observe_estimates
        client.on_auth_failed = lambda: entry.async_start_reauth(hass)
        heartbeat = ServiceHeartbeat(client)
        entry.runtime_data.heartbeat = heartbeat

        intent_rejected = vehicle_setup.service_intent_rejected(client)

        known_write_errors: tuple[str, ...] = ()

        def update_remote() -> None:
            nonlocal intent_rejected, known_write_errors
            rejected = vehicle_setup.service_intent_rejected(client)
            if rejected != intent_rejected and entry.state is ConfigEntryState.LOADED:
                # A change seen while the entry is still being set up waits
                # for the first update after it: only a loaded entry reloads.
                intent_rejected = rejected
                # Rebuild deferred vehicle owners after the reset, including
                # one acknowledged through another HA or API client. The
                # service and its heartbeat stay.
                hass.async_create_task(
                    async_reload_entry(hass, entry, force=True), "amtron_reload"
                )
            heartbeat.update()
            if not client.connected:
                # A command or diagnostics request can fail long before
                # the next scheduled poll. Reflect this in entity state now.
                key = {
                    "service_auth_failed": "service_auth_failed",
                    "service_identity_changed": "device_identity_changed",
                    "service_version_mismatch": "service_version_mismatch",
                }.get(client.failure_reason or "", "service_unavailable")
                coordinator.async_set_update_error(UpdateFailed(
                    translation_domain=DOMAIN, translation_key=key
                ))
            write_errors = tuple(client.snapshot.get("write_errors", ()))
            if write_errors != known_write_errors:
                known_write_errors = write_errors
                async_check_repairs(hass, entry)

        client.on_update = update_remote
        update_remote()
        try:
            await coordinator.async_config_entry_first_refresh()
        except BaseException:
            wallbox_answers = False
            raise
        validate_vehicle_selection()
        if automatic_selection_available(profiles(entry.options)):
            # Before the car's rules start: they rest for an unconfirmed car.
            entry.runtime_data.vehicle_binding = VehicleBinding(hass, entry)
            await entry.runtime_data.vehicle_binding.async_start()
        await vehicle_lifecycle.async_start_vehicle(hass, entry, options, validate_vehicle_selection)
        platforms = tuple(_entry_platforms(entry))
        await hass.config_entries.async_forward_entry_setups(
            entry, platforms
        )
        entry.runtime_data.loaded_platforms = platforms
        entry.async_on_unload(entry.add_update_listener(async_reload_entry))
        if entry.runtime_data.plug_charge is not None:
            entry.runtime_data.plug_charge.start()
        if entry.options.get(CONF_VEHICLE_AUTO_SELECTION) is True and not vehicle_setup.service_intent_rejected(client):
            detector = VehicleDetectionObserver(hass, entry)
            entry.runtime_data.vehicle_detection = detector
            detector.start()
        async_setup_repairs(hass, entry)
        _keep_unplug_rule_handed_over(hass, entry, controls=entry.runtime_data.controls)
    except BaseException as err:
        try:
            await _async_stop_runtime(entry.runtime_data)
        finally:
            # Whatever else fails, no service is left that nothing stops.
            if not remote:
                await _async_release_after_failure(
                    hass, entry, err, healthy=wallbox_answers,
                )
        raise
    vehicle_lifecycle.remember_vehicle(entry)
    return True


def _estimates_enabled(entry: MennekesAmtronConfigEntry) -> bool:
    """Whether any cost or loss estimate follows the charging sessions."""
    return (
        entry.options.get(CONF_CHARGING_COST_SOURCE, COST_SOURCE_DISABLED) != COST_SOURCE_DISABLED
        or LOSS in vehicle_features(entry)
    )


async def _async_switch_vehicle(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry,
) -> bool:
    """Apply a pure vehicle selection change without reloading entities.

    Returns False when anything else changed or the switch failed; the caller
    then reloads the entry, which retries the new vehicle's setup. An unload
    cancels the task running the switch and waits for it before it stops the
    runtime the switch is starting observers on.
    """
    def recover_cancelled_switch() -> None:
        # Rebuild partially stopped observers unless the entry or Home Assistant is stopping.
        if entry.state is ConfigEntryState.LOADED and not hass.is_stopping:
            hass.async_create_task(
                async_reload_entry(hass, entry, force=True), "amtron_reload"
            )

    runtime = entry.runtime_data
    task = asyncio.current_task()
    runtime.vehicle_switch = task
    try:
        return await vehicle_lifecycle.async_apply_selection(hass, entry, on_cancel=recover_cancelled_switch)
    finally:
        if runtime.vehicle_switch is task:
            runtime.vehicle_switch = None


async def _async_release_after_failure(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry, err: BaseException, *, healthy: bool,
) -> None:
    """Stop the embedded service unless only something else failed.

    A setup Home Assistant tries again while the wallbox answers, as over a
    car's settings, keeps the heartbeat until then.
    """
    if healthy and isinstance(err, ConfigEntryNotReady):
        async_release_unless_retried(hass, entry)
    else:
        await async_release(hass, entry.entry_id, force=True)


def _keep_unplug_rule_handed_over(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry, *, controls: bool,
) -> None:
    """Hand the option over again when the service lost it, e.g. a reinstalled app."""
    runtime = entry.runtime_data
    notice = FailureNotice(_LOGGER, "Control")
    busy: list[asyncio.Task[None]] = []

    async def hand_over() -> None:
        try:
            await _async_hand_over_unplug_rule(runtime.client, entry, controls=controls)
        except (DeviceError, HomeAssistantError) as err:
            notice.failed(
                "switching the release off after unplugging not handed to the service",
                getattr(err, "translation_key", None) or type(err).__name__,
            )
        else:
            notice.recovered("switching the release off after unplugging handed to the service")

    def compare() -> None:
        wanted = controls and entry.options.get(CONF_RELEASE_OFF_ON_UNPLUG) is True
        if (
            entry.state is ConfigEntryState.LOADED
            and not (busy and not busy[0].done())
            and runtime.client.connected
            and runtime.client.snapshot.get("control", {}).get("release_off_on_unplug") is not wanted
        ):
            busy[:] = [entry.async_create_background_task(hass, hand_over(), "amtron_unplug_rule")]

    entry.async_on_unload(runtime.coordinator.async_add_listener(compare))


async def _async_hand_over_unplug_rule(client: ServiceClient, entry: MennekesAmtronConfigEntry, *, controls: bool) -> None:
    """Tell the service whether to switch the release off after an unplug.

    The service that owns the bus applies the rule. After a rejected saved
    state it takes no setting; the reload that follows hands it over.
    """
    wanted = controls and entry.options.get(CONF_RELEASE_OFF_ON_UNPLUG) is True
    if (
        client.snapshot.get("control", {}).get("release_off_on_unplug") is not wanted
        and not vehicle_setup.service_intent_rejected(client)
    ):
        await client.execute("unplug_release_config", value=wanted)


def _entry_serial_binding(entry: MennekesAmtronConfigEntry) -> str | None:
    """The serial number this entry was set up for, if the wallbox has one."""
    serial = entry.data.get(CONF_SERIAL_NUMBER)
    return serial if isinstance(serial, str) and serial else None


async def async_unload_entry(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry
) -> bool:
    """Tear down one wallbox."""

    runtime_data = entry.runtime_data
    switch = runtime_data.vehicle_switch
    if switch is not None and not switch.done() and switch is not asyncio.current_task():
        # A vehicle switch must not start observers on a runtime that stops.
        switch.cancel()
        await asyncio.wait({switch})
    unloaded = await hass.config_entries.async_unload_platforms(
        entry, runtime_data.loaded_platforms
    )
    if not unloaded:
        return False
    retain_cost = runtime_data.retain_cost_on_unload
    if retain_cost:
        handoff = hass.data[RELOAD_HANDOFFS][entry.entry_id]
        handoff.charging_cost = runtime_data.charging_cost
    # A reload that also selects another car must end the old car's plan
    # pause, like an in-place switch; a plain reload or shutdown keeps it.
    previous = runtime_data.vehicle_profile_id
    options = vehicle_options(entry.options)
    withdraw = previous is not None and options.get(CONF_VEHICLE_PROFILE_ID) != previous
    # So does switching the car's departure planning off: the app would
    # otherwise keep planning a trip that Home Assistant no longer shows.
    withdraw = withdraw or (
        runtime_data.departure_observer is not None
        and not (vehicle_soc_is_configured(options) and departure_is_enabled(options))
    )
    try:
        await _async_stop_runtime(runtime_data, retain_cost=retain_cost, withdraw_plan=withdraw)
    finally:
        # Last: the car's observers above still withdraw through it.
        await async_release(hass, entry.entry_id)
    return unloaded


async def _async_stop_runtime(
    runtime: MennekesAmtronRuntimeData, *, retain_cost: bool = False,
    withdraw_plan: bool = False,
) -> None:
    """Release the same owners after partial setup and ordinary unloading.

    Detach source and polling listeners before their consumers; the client
    is closed last. One owner that fails to stop does not keep the others
    running; the first failure is raised after all of them stopped.
    """
    failure: Exception | None = None

    async def stop(step: Callable[[], Awaitable[object] | None]) -> None:
        nonlocal failure
        try:
            result = step()
            if inspect.isawaitable(result):
                await result
        except Exception as err:  # every owner still stops
            _LOGGER.debug("Stopping a part of the entry failed", exc_info=True)
            failure = failure or err

    if (detection := runtime.vehicle_detection) is not None:
        await stop(detection.stop)
    if (binding := runtime.vehicle_binding) is not None:
        await stop(binding.stop)
        await stop(binding.async_saved)
    if runtime.charge_watch_unsubscribe is not None:
        await stop(runtime.charge_watch_unsubscribe)
        runtime.charge_watch_unsubscribe = None
    if (gate := runtime.plug_charge) is not None:
        await stop(gate.async_stop)
    runtime.coordinator.observe_estimates = None
    if (loss := runtime.charge_loss) is not None:
        await stop(loss.async_stop)
    if (cost := runtime.charging_cost) is not None and not retain_cost:
        await stop(cost.async_stop)
    if (goal := runtime.cost_goal) is not None:
        await stop(goal.async_stop)
    if (plan := runtime.departure_observer) is not None:
        await stop(lambda: plan.async_stop(withdraw=withdraw_plan))
    if (soc := runtime.vehicle_soc) is not None:
        await stop(soc.async_stop)
    await runtime.client.async_close()
    if failure is not None:
        raise failure


async def async_reload_entry(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry, *, force: bool = False,
) -> None:
    """Reload the entry after its options changed.

    ``force`` reloads although no option changed, for a runtime that has to
    be built again; the embedded service is kept either way.
    """

    locks: dict[str, asyncio.Lock] = hass.data.setdefault(f"{DOMAIN}_reload_locks", {})
    async with locks.setdefault(entry.entry_id, asyncio.Lock()):
        await _async_reload_entry_locked(hass, entry, force)


async def _async_reload_entry_locked(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry, force: bool = False,
) -> None:
    """Inspect the current owner only after earlier option reloads finish."""

    runtime = getattr(entry, "runtime_data", None)
    cost = runtime.charging_cost if runtime is not None else None
    if runtime is not None and not force:
        # One record says which options run: ``vehicle_base_options``. What
        # changed against it decides, not a copy each owner keeps for itself.
        base = without_selection(entry.options)
        applied = runtime.vehicle_base_options
        changed = {key for key in base.keys() | applied.keys() if base.get(key) != applied.get(key)}
        gate = runtime.plug_charge
        if (
            changed and changed <= {CONF_VIRTUAL_PLUG_CHARGE, CONF_CHARGING_NETWORK_TARIFF, CONF_MINIMAL_DIAGNOSTICS}
            and runtime.entry_data == dict(entry.data)
            and (
                CONF_VIRTUAL_PLUG_CHARGE not in changed
                or (gate is not None and gate.switch_applied(base.get(CONF_VIRTUAL_PLUG_CHARGE)))
            )
            and (
                CONF_CHARGING_NETWORK_TARIFF not in changed
                or (cost is not None and cost.apply_tariff_update())
            )
        ):
            # Applied in place. The same update may also have changed the
            # vehicle, which must still be switched, not silently skipped.
            runtime.vehicle_base_options = base
        contradicted = (
            CONF_VIRTUAL_PLUG_CHARGE not in changed and gate is not None
            and gate.switch_contradicted(base.get(CONF_VIRTUAL_PLUG_CHARGE))
        )
        if not contradicted and await _async_switch_vehicle(hass, entry):
            return
        # A reload that also selects another car keeps the previous car's trip.
        await vehicle_setup.async_park_trip(hass, entry)
    retain_cost = cost is not None and cost.retain_for_reload(entry)
    if runtime is not None:
        runtime.retain_cost_on_unload = retain_cost
    if runtime is not None and retain_cost:
        handoff = RuntimeHandoff(identity=runtime.identity)
        hass.data.setdefault(RELOAD_HANDOFFS, {})[entry.entry_id] = handoff
    # The embedded service keeps its connection and heartbeat through this.
    mark_reloading(hass, entry.entry_id, True)
    try:
        await hass.config_entries.async_reload(entry.entry_id)
    finally:
        mark_reloading(hass, entry.entry_id, False)
        if entry.state not in (
            ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY, ConfigEntryState.FAILED_UNLOAD,
        ):
            # A setup that is tried again has decided about the service itself,
            # and an entry that could not be unloaded still runs on it.
            await async_release(hass, entry.entry_id)
        if runtime is not None and retain_cost:
            runtime.retain_cost_on_unload = False
            unused = hass.data.get(RELOAD_HANDOFFS, {}).pop(entry.entry_id, None)
            if unused is not None:
                await unused.async_close()


async def async_remove_entry(
    hass: HomeAssistant, entry: MennekesAmtronConfigEntry
) -> None:
    """Remove repairs owned by a deleted entry, also on HA before 2026.11."""

    hass.data.get(f"{DOMAIN}_reload_locks", {}).pop(entry.entry_id, None)
    await async_forget(hass, entry.entry_id)
    await VehicleTargetStore(hass, entry.entry_id, "").async_remove()
    await VehicleTripStore(hass, entry.entry_id, "").async_remove()
    await VehiclePhaseStore(hass, entry.entry_id, "").async_remove()
    await VehicleBindingStore(hass, entry.entry_id, "").async_remove()
    await LossStore(hass, entry.entry_id, "").async_remove()
    await async_prune_profile_losses(hass, entry.entry_id, ())
    await ModelStore(hass, entry.entry_id, "", kind="charging_cost", model=LastChargingCost).async_remove()
    _delete_issues(hass, entry)


def _delete_issues(hass: HomeAssistant, entry: MennekesAmtronConfigEntry) -> None:
    prefix = f"{entry.entry_id}_"
    for domain, issue_id in tuple(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(prefix):
            ir.async_delete_issue(hass, domain, issue_id)


def _entry_platforms(entry: MennekesAmtronConfigEntry) -> list[Platform]:
    """Return the platforms this entry exposes.

    A direct connection set to read only shows no controls. With the app, the
    controls stay and follow the app's write permission through availability.
    """

    platforms = list(READ_PLATFORMS)
    if CONF_SERVER_URL in entry.data or control_mode_is_master(dict(entry.options)):
        platforms.extend(CONTROL_PLATFORMS)
    elif profiles(entry.options):
        # The vehicle choice is a setting of the entry, not a wallbox control.
        platforms.append(Platform.SELECT)
    return platforms


def _scan_interval(entry: MennekesAmtronConfigEntry) -> float:
    # With the app, HA fetches its status at the default pace; the app's own
    # settings decide how often the wallbox is read.
    if CONF_SERVER_URL in entry.data:
        return float(DEFAULT_SCAN_INTERVAL_SECONDS)
    value = entry.options.get(CONF_SCAN_INTERVAL_SECONDS, DEFAULT_SCAN_INTERVAL_SECONDS)
    return float(value)


__all__ = ["WallboxData", "async_setup", "async_setup_entry", "async_unload_entry"]
