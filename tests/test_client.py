from __future__ import annotations

import asyncio
import gc
import logging
import weakref

import pytest
from pymodbus.exceptions import ModbusIOException
from pymodbus.pdu import ExceptionResponse

from custom_components.mennekes_amtron_rtu.device import registers as R
from custom_components.mennekes_amtron_rtu.device.client import (
    MennekesModbusClient,
    SerialConfig,
    create_serial_client,
)
from custom_components.mennekes_amtron_rtu.device.client_errors import (
    AmtronBusError,
    AmtronConnectionError,
    AmtronRateLimitedError,
    AmtronWriteRejectedError,
)
from custom_components.mennekes_amtron_rtu.device.register_blocks import REGISTER_BLOCKS
from tests.fakes import FakeModbusClient, device_bank

CONFIG = SerialConfig(port="/dev/fake", device_id=50)


def test_default_client_factory_does_not_retain_its_owner():
    enabled = gc.isenabled()
    gc.disable()
    try:
        client = MennekesModbusClient(CONFIG)
        reference = weakref.ref(client)
        trace_connect = client._trace_connect
        del client
        assert reference() is None
        trace_connect(True)
    finally:
        if enabled:
            gc.enable()


def test_failed_write_separates_bus_wait_from_transaction_time():
    async def run():
        clock = [0.0]
        reading, release = asyncio.Event(), asyncio.Event()

        class BusyTransport(FakeModbusClient):
            async def read_holding_registers(self, address, *, count, device_id):
                reading.set()
                await release.wait()
                clock[0] = 2.0
                return await super().read_holding_registers(address, count=count, device_id=device_id)

            async def write_register(self, address, value, *, device_id):
                clock[0] = 3.0
                raise ModbusIOException("lost reply containing secret-value")

        client = _client(BusyTransport(device_bank()), clock)
        await client.async_connect()
        read = asyncio.create_task(client.async_read_register(R.EVSE_STATE))
        await reading.wait()
        write = asyncio.create_task(client.async_write_register(R.HEARTBEAT, 0x55AA, priority=True))
        await asyncio.sleep(0)
        release.set()
        await read
        with pytest.raises(AmtronBusError):
            await write
        row, = client.write_trace.snapshot()
        assert row["queue_wait_ms"] == 2000
        assert row["transaction_ms"] == 1000
        assert row["tx_packets"] is None  # Injected transport has no packet callback.
        assert "secret-value" not in repr(row)
        await client.async_close()

    asyncio.run(run())


@pytest.mark.parametrize("outcome", ["success", "uncertain", "cancelled", "rejected"])
def test_write_floor_starts_after_delayed_transaction(outcome):
    clock = [0.0]

    class DelayedTransport(FakeModbusClient):
        async def write_registers(self, address, values, *, device_id):
            clock[0] += 4
            if outcome == "uncertain":
                raise ModbusIOException("lost response")
            if outcome == "cancelled":
                raise asyncio.CancelledError
            if outcome == "rejected":
                return ExceptionResponse(0x10, 3)
            return await super().write_registers(address, values, device_id=device_id)

    async def run():
        transport = DelayedTransport(device_bank())
        client = _client(transport, clock)
        await client.async_connect()
        if outcome == "success":
            await client.async_write_register(R.CHARGING_CURRENT_EMS, 8, min_interval=5)
        else:
            error = asyncio.CancelledError if outcome == "cancelled" else AmtronBusError
            with pytest.raises(error):
                await client.async_write_register(R.CHARGING_CURRENT_EMS, 8, min_interval=5)
        clock[0] = 5
        if outcome == "rejected":
            client.check_write_interval(R.CHARGING_CURRENT_EMS, min_interval=5)
        else:
            with pytest.raises(AmtronRateLimitedError) as limited:
                await client.async_write_register(R.CHARGING_CURRENT_EMS, 9, min_interval=5)
            assert limited.value.retry_after == 4
            clock[0] = 9
            client.check_write_interval(R.CHARGING_CURRENT_EMS, min_interval=5)
        await client.async_close()

    asyncio.run(run())


def _client(
    transport: FakeModbusClient, monotonic: list[float] | None = None
) -> MennekesModbusClient:
    clock = monotonic if monotonic is not None else [0.0]
    return MennekesModbusClient(
        CONFIG,
        client_factory=lambda _config: transport,
        monotonic=lambda: clock[0],
    )


def test_connect_opens_the_transport_once() -> None:
    transport = FakeModbusClient()

    async def run() -> None:
        client = _client(transport)
        assert not client.connected
        await client.async_connect()
        await client.async_connect()
        assert client.connected
        await client.async_close()
        assert transport.close_calls == 1

    asyncio.run(run())


def test_a_refused_port_raises_a_connection_error() -> None:
    transport = FakeModbusClient()
    transport.connect_result = False

    async def run() -> None:
        with pytest.raises(AmtronConnectionError, match="/dev/fake"):
            await _client(transport).async_connect()

    asyncio.run(run())


def test_an_oserror_from_pyserial_becomes_a_connection_error() -> None:
    transport = FakeModbusClient()
    transport.connect_error = OSError("no such device")

    async def run() -> None:
        with pytest.raises(AmtronConnectionError, match="no such device"):
            await _client(transport).async_connect()

    asyncio.run(run())


def test_closing_an_unopened_client_is_a_no_op() -> None:
    asyncio.run(_client(FakeModbusClient()).async_close())


def test_reading_without_a_connection_is_refused() -> None:
    async def run() -> None:
        with pytest.raises(AmtronConnectionError, match="not connected"):
            await _client(FakeModbusClient()).async_read_register(R.EVSE_STATE)

    asyncio.run(run())


def test_block_and_register_reads_decode_device_words() -> None:
    transport = FakeModbusClient(device_bank())
    block = next(block for block in REGISTER_BLOCKS if block.name == "status")

    async def run() -> None:
        client = _client(transport)
        await client.async_connect()
        assert await client.async_read_block(block) == {
            "evse_state": 1,
            "authorization_status": 1,
            "downgrade_status": 1,
            "phase_rotation": 0,
        }
        assert await client.async_read_register(R.MAX_EVSE_CURRENT) == 16.0
        assert await client.async_read_words(address=0x0100, count=2) == [1, 1]

    asyncio.run(run())


def test_the_bus_lock_serializes_overlapping_reads() -> None:
    transport = FakeModbusClient(device_bank())
    transport.read_delay = 0.01

    async def run() -> None:
        client = _client(transport)
        await client.async_connect()
        await asyncio.gather(
            *(client.async_read_register(R.EVSE_STATE) for _ in range(5))
        )
        assert transport.max_concurrent == 1

    asyncio.run(run())


def test_writes_go_out_as_the_documented_function_codes() -> None:
    transport = FakeModbusClient(device_bank())

    async def run() -> None:
        client = _client(transport)
        await client.async_connect()
        await client.async_write_register(R.CHARGING_RELEASE, 1)
        await client.async_write_register(R.CHARGING_CURRENT_EMS, 6.0)
        assert transport.writes[0] == (R.CHARGING_RELEASE.address, [1])
        assert len(transport.writes[1][1]) == 2

    asyncio.run(run())


def test_a_write_inside_the_interval_is_rate_limited() -> None:
    transport = FakeModbusClient(device_bank())
    clock = [100.0]

    async def run() -> None:
        client = _client(transport, clock)
        await client.async_connect()
        await client.async_write_register(R.CHARGING_CURRENT_EMS, 6.0, min_interval=5.0)
        with pytest.raises(AmtronRateLimitedError) as excinfo:
            await client.async_write_register(
                R.CHARGING_CURRENT_EMS, 7.0, min_interval=5.0
            )
        assert excinfo.value.retry_after == pytest.approx(5.0)
        clock[0] += 5.0
        await client.async_write_register(R.CHARGING_CURRENT_EMS, 8.0, min_interval=5.0)
        assert len(transport.writes) == 2

    asyncio.run(run())


def test_a_definitely_rejected_write_does_not_start_the_rate_limit() -> None:
    transport = FakeModbusClient(device_bank())
    transport.write_exceptions[R.CHARGING_RELEASE.address] = 0x01

    async def run() -> None:
        client = _client(transport)
        await client.async_connect()
        with pytest.raises(AmtronWriteRejectedError):
            await client.async_write_register(R.CHARGING_RELEASE, 1, min_interval=5.0)
        transport.write_exceptions.clear()
        await client.async_write_register(R.CHARGING_RELEASE, 1, min_interval=5.0)
        assert transport.writes == [(R.CHARGING_RELEASE.address, [1])]

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["lost_reply", "missing_reply", "device_failure", "cancelled"])
def test_an_uncertain_write_keeps_the_register_interval(failure: str) -> None:
    class LostReplyClient(FakeModbusClient):
        first = True

        async def write_registers(self, address, values, *, device_id=1):
            response = await super().write_registers(address, values, device_id=device_id)
            if not self.first:
                return response
            self.first = False
            if failure == "lost_reply":
                raise ModbusIOException("reply lost after the write")
            if failure == "cancelled":
                raise asyncio.CancelledError
            if failure == "device_failure":
                return ExceptionResponse(0x10, 0x04)
            return None

    async def run() -> None:
        transport = LostReplyClient(device_bank())
        clock = [100.0]
        client = _client(transport, clock)
        await client.async_connect()
        with pytest.raises(asyncio.CancelledError if failure == "cancelled" else AmtronBusError):
            await client.async_write_register(R.CHARGING_CURRENT_EMS, 6.0)
        clock[0] += 1
        with pytest.raises(AmtronRateLimitedError):
            await client.async_write_register(R.CHARGING_CURRENT_EMS, 10.0)
        assert len(transport.writes) == 1
        clock[0] += 4
        await client.async_write_register(R.CHARGING_CURRENT_EMS, 10.0)
        assert len(transport.writes) == 2
        await client.async_close()

    asyncio.run(run())


def test_the_real_factory_builds_an_rtu_client() -> None:
    async def run() -> None:
        client = create_serial_client(
            SerialConfig(port="/dev/null", baudrate=57600, stopbits=2)
        )
        assert client.comm_params.baudrate == 57600
        assert client.comm_params.stopbits == 2
        assert client.comm_params.comm_name

    asyncio.run(run())


def test_a_transport_without_close_is_tolerated() -> None:
    class NoClose(FakeModbusClient):
        close = None

    async def run() -> None:
        transport = NoClose()
        client = _client(transport)
        await client.async_connect()
        await client.async_close()

    asyncio.run(run())


def test_an_async_close_is_awaited() -> None:
    class AsyncClose(FakeModbusClient):
        async def close(self) -> None:  # type: ignore[override]
            self.close_calls += 1
            self.connected = False

    async def run() -> None:
        transport = AsyncClose()
        client = _client(transport)
        await client.async_connect()
        await client.async_close()
        assert transport.close_calls == 1

    asyncio.run(run())


# --- the heartbeat's claim on the bus --------------------------------------


def test_a_priority_write_overtakes_the_queued_readers() -> None:
    """The heartbeat waits for the transfer in flight, not for the queue.

    One fair lock let a heartbeat queue behind every reader, so a stalling
    device -- where each wait is a full timeout plus its retries -- pushed the
    gap between two heartbeats past what the wallbox allows.
    """

    order: list[str] = []
    release = asyncio.Event()

    class BlockingTransport(FakeModbusClient):
        async def read_holding_registers(
            self, address: int, *, count: int = 1, device_id: int = 1
        ):
            order.append(f"read:{address:#06x}")
            if address == REGISTER_BLOCKS[0].address:
                await release.wait()
            return await super().read_holding_registers(
                address, count=count, device_id=device_id
            )

        async def write_register(self, address: int, value: int, *, device_id: int = 1):
            order.append("write")
            return await super().write_register(address, value, device_id=device_id)

    async def run() -> None:
        transport = BlockingTransport(device_bank())
        client = _client(transport)
        await client.async_connect()

        # One reader takes the bus and stalls on it.
        first = asyncio.create_task(client.async_read_block(REGISTER_BLOCKS[0]))
        await asyncio.sleep(0)
        # Two more readers queue up behind it.
        queued = [
            asyncio.create_task(client.async_read_block(block))
            for block in REGISTER_BLOCKS[1:3]
        ]
        await asyncio.sleep(0)
        # The heartbeat arrives last of all.
        beat = asyncio.create_task(
            client.async_write_register(R.HEARTBEAT, 0x55AA, priority=True)
        )
        await asyncio.sleep(0)

        release.set()
        await asyncio.gather(first, beat, *queued)

    asyncio.run(run())
    assert order[0] == f"read:{REGISTER_BLOCKS[0].address:#06x}"
    # Last in, yet served before the two readers that were already waiting.
    assert order[1] == "write"
    assert len(order) == 4


def test_an_ordinary_write_waits_its_turn() -> None:
    """Only the heartbeat skips the queue; a user write does not."""

    order: list[str] = []
    release = asyncio.Event()

    class BlockingTransport(FakeModbusClient):
        async def read_holding_registers(
            self, address: int, *, count: int = 1, device_id: int = 1
        ):
            order.append("read")
            if address == REGISTER_BLOCKS[0].address:
                await release.wait()
            return await super().read_holding_registers(
                address, count=count, device_id=device_id
            )

        async def write_register(self, address: int, value: int, *, device_id: int = 1):
            order.append("write")
            return await super().write_register(address, value, device_id=device_id)

    async def run() -> None:
        transport = BlockingTransport(device_bank())
        client = _client(transport)
        await client.async_connect()

        first = asyncio.create_task(client.async_read_block(REGISTER_BLOCKS[0]))
        await asyncio.sleep(0)
        queued = asyncio.create_task(client.async_read_block(REGISTER_BLOCKS[1]))
        await asyncio.sleep(0)
        write = asyncio.create_task(client.async_write_register(R.CHARGING_RELEASE, 1))
        await asyncio.sleep(0)

        release.set()
        await asyncio.gather(first, queued, write)

    asyncio.run(run())
    assert order == ["read", "read", "write"]


def test_a_priority_write_can_interrupt_registerwise_fallback() -> None:
    """A rejected block must not lock out the heartbeat for ten transfers."""
    from pymodbus.pdu import ExceptionResponse

    async def run() -> None:
        order: list[str] = []
        entered = asyncio.Event()
        release = asyncio.Event()
        block = next(b for b in REGISTER_BLOCKS if b.name == "measurements")

        class Transport(FakeModbusClient):
            async def read_holding_registers(
                self, address: int, *, count: int = 1, device_id: int = 1
            ):
                if count == block.count:
                    return ExceptionResponse(3, 2)
                order.append("read")
                if address == block.address:
                    entered.set()
                    await release.wait()
                return await super().read_holding_registers(
                    address, count=count, device_id=device_id
                )

            async def write_register(
                self, address: int, value: int, *, device_id: int = 1
            ):
                order.append("heartbeat")
                return await super().write_register(address, value, device_id=device_id)

        client = _client(Transport(device_bank()))
        await client.async_connect()
        reading = asyncio.create_task(client.async_read_block(block))
        await entered.wait()
        heartbeat = asyncio.create_task(
            client.async_write_register(R.HEARTBEAT, 0x55AA, priority=True)
        )
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(reading, heartbeat)
        assert order[:2] == ["read", "heartbeat"]
        await client.async_close()

    asyncio.run(run())


def test_the_current_register_enforces_its_floor_without_caller_opt_in() -> None:
    async def run() -> None:
        client = _client(FakeModbusClient(device_bank()))
        await client.async_connect()
        await client.async_write_register(R.CHARGING_CURRENT_EMS, 6)
        with pytest.raises(AmtronRateLimitedError):
            await client.async_write_register(R.CHARGING_CURRENT_EMS, 8)
        await client.async_close()

    asyncio.run(run())


def test_a_lost_reply_is_demoted_but_other_pymodbus_errors_stay(caplog, monkeypatch) -> None:
    from pymodbus.logging import Log

    from custom_components.mennekes_amtron_rtu.device.client import _OWN_TRANSACTION

    lost = "No response received after 3 retries, continue with next request"
    # pymodbus keeps its last message module-wide; start from a clean state.
    monkeypatch.setattr(Log, "last_log_text", "")
    monkeypatch.setattr(Log, "repeat_log", False)
    monkeypatch.setattr(Log, "frame_dump", [])
    # Another pymodbus user in the same process keeps its errors, repeats included.
    with caplog.at_level(logging.INFO, logger="pymodbus.logging"):
        Log.error(lost)
        Log.error(lost)
    assert [record.levelname for record in caplog.records] == ["ERROR", "ERROR"]
    assert caplog.records[1].getMessage() == "Repeating...."
    caplog.clear()
    token = _OWN_TRANSACTION.set(True)
    try:
        with caplog.at_level(logging.INFO, logger="pymodbus.logging"):
            # Our own lost replies, the second one collapsed by pymodbus.
            Log.error("No response received after 0 retries, continue with next request")
            Log.error("No response received after 0 retries, continue with next request")
            Log.error("ERROR: request uses device id=1 but received 2.")
            # A repeat of a real error stays an error.
            Log.error("ERROR: request uses device id=1 but received 2.")
        assert [record.getMessage()[:22] for record in caplog.records] == [
            "ERROR: request uses de", "Repeating....",
        ]
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger="pymodbus.logging"):
            Log.error("No response received after 1 retries, continue with next request")
            Log.error("No response received after 1 retries, continue with next request")
        assert [record.levelname for record in caplog.records] == ["DEBUG", "DEBUG"]
    finally:
        _OWN_TRANSACTION.reset(token)


def test_a_late_reply_is_demoted_only_on_our_connection(caplog, monkeypatch) -> None:
    from pymodbus.logging import Log

    from custom_components.mennekes_amtron_rtu.device.client import _OWN_CONNECTION

    late = "ERROR: received pdu without a corresponding request, IGNORING"
    monkeypatch.setattr(Log, "last_log_text", "")
    monkeypatch.setattr(Log, "repeat_log", False)
    # Another pymodbus user in the same process keeps its warnings.
    with caplog.at_level(logging.INFO, logger="pymodbus.logging"):
        Log.warning(late)
    assert [record.levelname for record in caplog.records] == ["WARNING"]
    caplog.clear()
    monkeypatch.setattr(Log, "last_log_text", "")
    token = _OWN_CONNECTION.set(True)
    try:
        with caplog.at_level(logging.INFO, logger="pymodbus.logging"):
            # Ours, the second one collapsed by pymodbus.
            Log.warning(late)
            Log.warning(late)
            # A lost reply outside a transaction is not ours to hide.
            Log.error("No response received after 0 retries, continue with next request")
        assert [record.levelname for record in caplog.records] == ["ERROR"]
    finally:
        _OWN_CONNECTION.reset(token)


def test_the_lost_reply_mark_ends_with_its_transaction(monkeypatch) -> None:
    from custom_components.mennekes_amtron_rtu.device import _client_read
    from custom_components.mennekes_amtron_rtu.device import client as client_module

    async def run() -> None:
        transport = FakeModbusClient(device_bank())
        client = MennekesModbusClient(CONFIG, client_factory=lambda _config: transport)
        await client.async_connect()
        seen: list[bool] = []
        original = _client_read.read_words

        async def read_words(*args, **kwargs):
            seen.append(client_module._OWN_TRANSACTION.get())
            return await original(*args, **kwargs)

        monkeypatch.setattr(_client_read, "read_words", read_words)
        await client.async_read_register(R.EVSE_STATE)
        assert seen
        assert all(seen)
        # Neither this task nor one it starts later inherits the mark.
        assert client_module._OWN_TRANSACTION.get() is False
        async def read_mark() -> bool:
            return client_module._OWN_TRANSACTION.get()

        assert await asyncio.create_task(read_mark()) is False
        await client.async_close()

    asyncio.run(run())


def test_a_write_refused_before_it_is_sent_leaves_the_line_unsuspected() -> None:
    transport = FakeModbusClient(device_bank())

    async def run() -> None:
        client = _client(transport)
        await client.async_connect()
        marked = []
        client._quiet.unanswered = lambda: marked.append(1)
        with pytest.raises(AmtronWriteRejectedError, match="finite"):
            await client.async_write_register(R.CHARGING_CURRENT_EMS, float("nan"))
        assert marked == []
        assert transport.writes == []

    asyncio.run(run())



@pytest.mark.parametrize("guarded", ["before_write", "precondition"])
def test_a_guard_is_judged_after_the_line_fell_silent(guarded) -> None:
    from custom_components.mennekes_amtron_rtu.device.bus_quiet import BusQuiet

    transport = FakeModbusClient(device_bank())

    async def run() -> None:
        client = _client(transport)
        await client.async_connect()
        client._quiet = BusQuiet(quiet=0.05)
        client._quiet.unanswered()
        stopped: list[bool] = []

        def guard() -> None:
            if stopped:
                raise RuntimeError("stop latched")

        async def precondition(_read) -> None:
            return None

        # A stop arrives while the write waits for the line to fall silent.
        asyncio.get_running_loop().call_later(0.02, stopped.append, True)
        with pytest.raises(RuntimeError, match="stop latched"):
            await client.async_write_register(
                R.CHARGING_RELEASE, 1, before_write=guard,
                precondition=precondition if guarded == "precondition" else None,
            )
        assert transport.writes == []
        # A refused guard costs no interval: the next allowed write goes out.
        stopped.clear()
        await client.async_write_register(R.CHARGING_RELEASE, 1, before_write=guard)
        assert transport.writes == [(R.CHARGING_RELEASE.address, [1])]

    asyncio.run(run())


@pytest.mark.parametrize("settles", [True, False])
def test_a_live_check_that_left_the_line_unsure_is_made_again(settles) -> None:
    from custom_components.mennekes_amtron_rtu.device.bus_quiet import BusQuiet

    transport = FakeModbusClient(device_bank())

    async def run() -> None:
        client = _client(transport)
        await client.async_connect()
        client._quiet = BusQuiet(quiet=0.05)
        loop = asyncio.get_running_loop()
        states: list[str] = []
        wallbox = ["idle"]

        async def require_idle(read) -> None:
            await read(R.EVSE_STATE)
            states.append(wallbox[0])
            if wallbox[0] != "idle":
                raise RuntimeError("restart requires idle")
            if not states[1:] or not settles:
                # The read needed a retry: an answer may still be on its way,
                # and while the line falls silent the wallbox starts charging.
                client._quiet.unanswered()
                if settles:
                    loop.call_later(0.02, wallbox.__setitem__, 0, "charging")

        if settles:
            with pytest.raises(RuntimeError, match="requires idle"):
                await client.async_write_register(R.SYSTEM_RESTART, 0xBB, precondition=require_idle)
            assert states == ["idle", "charging"]
        else:
            with pytest.raises(AmtronConnectionError, match="not quiet"):
                await client.async_write_register(R.SYSTEM_RESTART, 0xBB, precondition=require_idle)
            assert states == ["idle", "idle"]
        assert transport.writes == []

    asyncio.run(run())
