"""Power learning never joins different cars, settings or invalid meter windows."""
from __future__ import annotations

import pytest

from custom_components.mennekes_amtron_rtu.device.power_window import PowerWindow


def sample(window, **overrides):
    values = {"at": 1000.0, "total": 100.0, "phases": 3, "current": 16.0, "vehicle": "car"}
    return window.sample(**(values | overrides))


def test_window_ignores_duplicate_reads_and_uses_actual_elapsed_time():
    window = PowerWindow()
    assert sample(window) is None
    # The first reading that shows the car drawing starts the window.
    assert sample(window, at=1060, total=100.05) is None
    assert sample(window, at=1060, total=100.05) is None
    assert sample(window, at=1179, total=100.15) is None
    assert sample(window, at=1180, total=100.25) == pytest.approx(6)
    assert window.start == (1180, 100.25, 3, 16)
    window.reset()
    assert window.start is window.vehicle is None
    assert not window.drawing


def test_a_car_that_still_wakes_up_teaches_nothing_until_it_draws():
    window = PowerWindow()
    # It draws nothing for a minute after the start, then 11 kW.
    assert sample(window, at=1000, total=100.0) is None
    assert sample(window, at=1060, total=100.0) is None
    assert sample(window, at=1120, total=100.1) is None
    assert window.start == (1120, 100.1, 3, 16)
    assert sample(window, at=1240, total=100.1 + 11 * 120 / 3600) == pytest.approx(11)


@pytest.mark.parametrize("changes", [
    {"vehicle": "other"}, {"phases": 1}, {"current": 10},
    {"at": 900}, {"total": 99}, {"total": -1},
    {"at": float("nan")}, {"total": float("inf")},
])
def test_discontinuities_do_not_teach_a_power(changes):
    window = PowerWindow()
    sample(window)
    assert sample(window, **({"at": 1120, "total": 100.2} | changes)) is None
