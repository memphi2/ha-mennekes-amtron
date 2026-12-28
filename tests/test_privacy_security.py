"""Meta tests: the repository must not ship identifying or secret values."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import check_legal_audit
import check_repo
import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "mennekes_amtron_rtu"
@pytest.mark.parametrize("suffix", [".js", ".cjs", ".html", ".css"])
def test_frontend_assets_are_scanned_without_reporting_secret_contents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suffix: str
) -> None:
    asset = tmp_path / f"app{suffix}"
    asset.write_text("-----BEGIN PRIVATE KEY-----\nsynthetic regression marker\n")
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)

    assert check_repo.check_secrets([asset]) == [
        f"app{suffix} contains a secret or identifying value"
    ]


def test_the_manifest_names_the_public_integration_maintainer() -> None:
    manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest.pop("codeowners") == ["@memphi2"]
    assert "@" not in json.dumps(manifest)


def test_the_manifest_requests_only_reviewed_runtime_dependencies_as_minimums() -> None:
    manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["requirements"] == ["pymodbus[serial]>=3.13.1"]


def test_standalone_service_keeps_its_explicit_cryptography_dependency() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "cryptography>=48.0.1" in project["project"]["dependencies"]
    requirements = (ROOT / "requirements-service.txt").read_text(encoding="utf-8").splitlines()
    assert any(line.startswith("cryptography==50.0.2 --hash=sha256:") for line in requirements)


def test_diagnostics_never_report_the_port_or_the_serial_number() -> None:
    import asyncio

    from pymodbus.exceptions import ConnectionException

    from custom_components.mennekes_amtron_rtu.device.capabilities import (
        supported_blocks,
    )
    from custom_components.mennekes_amtron_rtu.diagnostics import (
        async_get_config_entry_diagnostics,
    )
    from tests.ha_fakes import build_runtime

    async def run() -> None:
        hass, entry, wallbox = await build_runtime()
        message = "ABC123456789 failed on /dev/fake"
        # Every raw block read fails with a message naming both identifiers.
        for block in supported_blocks(entry.runtime_data.identity.layout_version):
            wallbox.read_exceptions[block.address] = ConnectionException(message)
        dump = await async_get_config_entry_diagnostics(hass, entry)
        assert dump["registers"]
        assert all("error" in block for block in dump["registers"].values())
        assert "/dev/fake" not in repr(dump)
        assert "ABC123456789" not in repr(dump)
        assert "serial_number" not in dump["registers"]
        assert dump["device"]["serial_number_hash"]

    asyncio.run(run())


@pytest.mark.parametrize("marker", [
    "password = 'synthetic-only'", "ssh-rsa AAAA", "/dev/serial/by-id/usb-123456789012",
])
def test_private_values_are_reported_by_path_only(tmp_path, monkeypatch, marker):
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    source = tmp_path / "example.yaml"
    source.write_text(marker)
    assert check_repo.check_secrets([source]) == ["example.yaml contains a secret or identifying value"]


def test_vendor_documents_are_rejected_even_when_force_added():
    assert check_legal_audit._check_tracked_payloads([Path("manual.pdf")])


def test_the_brand_assets_are_the_reviewed_ones() -> None:
    import hashlib

    expected = "1ec09c77821817d235eb180da6ca006ab305074ffdcda0e2a44b7b85a4897c63"
    for name in ("icon.png", "logo.png"):
        digest = hashlib.sha256((COMPONENT / "brand" / name).read_bytes()).hexdigest()
        assert digest == expected
    assert expected == check_legal_audit.PROJECT_OWNED_BRAND_HASH


def test_minimal_export_is_cached_and_excludes_presence_and_identifiers() -> None:
    import asyncio
    from unittest.mock import patch

    from custom_components.mennekes_amtron_rtu.diagnostics import (
        async_get_config_entry_diagnostics,
    )
    from tests.ha_fakes import build_runtime

    async def run() -> None:
        hass, entry, _ = await build_runtime()
        entry.options = {"minimal_diagnostics": True}
        with patch.object(entry.runtime_data.client, "request", side_effect=AssertionError):
            dump = await async_get_config_entry_diagnostics(hass, entry)
        assert set(dump) == {
            "minimal", "bus", "layout_version", "connected", "last_update_success",
            "failed_transactions", "retried_transactions",
        }
        assert dump["bus"] == {"transport": "direct"}

    asyncio.run(run())
