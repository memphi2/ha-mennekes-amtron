"""Shared test setup."""

from __future__ import annotations

import pytest

from custom_components.mennekes_amtron_rtu.device import server


@pytest.fixture(autouse=True)
def keep_the_test_process_privileges(monkeypatch):
    """The service's start gives up privileges for good; a test run must not."""
    monkeypatch.setattr(server, "drop_capabilities", lambda: None)


@pytest.fixture(autouse=True)
def manage_fake_directories(monkeypatch, tmp_path_factory):
    """Keep simulated service and HA files under pytest's retention policy."""
    from tests import ha_fakes

    monkeypatch.setattr(ha_fakes, "mkdtemp", lambda prefix: str(tmp_path_factory.mktemp(prefix)))
