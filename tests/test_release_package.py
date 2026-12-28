"""Meta tests: the release artifacts have to be buildable and complete."""

from __future__ import annotations

import hashlib
import importlib
import json
import shutil
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from scripts.audit_github_public import scan_archive

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))


def _build(tmp_path: Path) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "build_hacs_release.py"),
            "--print-path",
            "--output-dir",
            str(tmp_path),
        ],
        capture_output=True,
        check=False,
        text=True,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr
    path = tmp_path / json.loads((ROOT / "hacs.json").read_text())["filename"]
    assert result.stdout.strip() == str(path)
    return path


def test_the_hacs_zip_has_no_wrapping_directory(tmp_path: Path) -> None:
    """HACS extracts the archive into custom_components/mennekes_amtron_rtu."""

    hacs_zip = _build(tmp_path)
    assert not scan_archive(hacs_zip.read_bytes())
    with zipfile.ZipFile(hacs_zip) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["domain"] == "mennekes_amtron_rtu"
    assert "manifest.json" in names
    assert "strings.json" in names
    assert "quality_scale.yaml" not in names
    assert {name for name in names if name.startswith("translations/")} == {
        f"translations/{path.name}"
        for path in (ROOT / "custom_components/mennekes_amtron_rtu/translations").glob("*.json")
    }
    assert "brand/icon.png" in names
    assert not any(name.startswith("custom_components/") for name in names)
    assert not any(name.endswith(".pyc") for name in names)


def test_installing_the_hacs_zip_keeps_an_existing_tcp_component(
    tmp_path: Path,
) -> None:
    """HACS extracts into the RTU component directory, alongside TCP."""

    hacs_zip = _build(tmp_path / "build")
    target = tmp_path / "config"
    target.mkdir()
    # A TCP integration using the original domain must remain untouched.
    tcp = target / "custom_components" / "mennekes_amtron"
    tcp.mkdir(parents=True)
    sentinel = tcp / "manifest.json"
    sentinel.write_text('{"domain": "mennekes_amtron", "name": "TCP"}')
    component = target / "custom_components" / "mennekes_amtron_rtu"
    with zipfile.ZipFile(hacs_zip) as archive:
        archive.extractall(component)
    assert sentinel.read_text() == '{"domain": "mennekes_amtron", "name": "TCP"}'
    assert list(tcp.iterdir()) == [sentinel]
    assert (component / "manifest.json").is_file()
    assert (component / "translations" / "de.json").is_file()
    assert (component / "brand" / "icon.png").is_file()


def test_home_assistant_loads_the_extracted_hacs_release(tmp_path: Path) -> None:
    """Load only the installed files, even on HA versions without Marketplace."""
    config = tmp_path / "config"
    with zipfile.ZipFile(_build(tmp_path)) as archive:
        archive.extractall(config / "custom_components" / "mennekes_amtron_rtu")
    # pytest already imported the checkout. Isolate HA from it and PYTHONPATH.
    probe = """
import asyncio
import sys
from pathlib import Path
from homeassistant import core, loader

async def run():
    config = Path.cwd()
    sys.path.insert(0, str(config))
    hass = core.HomeAssistant(str(config))
    loader.async_setup(hass)
    try:
        integration = await loader.async_get_integration(hass, "mennekes_amtron_rtu")
        assert integration.config_flow
        flow = await integration.async_get_platform("config_flow")
        assert Path(flow.__file__).resolve().is_relative_to(config)
        for platform in ("embedded", "service_client", "diagnostics", "repairs"):
            module = await integration.async_get_platform(platform)
            assert Path(module.__file__).resolve().is_relative_to(config)
    finally:
        await hass.async_stop()

asyncio.run(run())
"""
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe], cwd=config, check=True, timeout=60
    )


def test_the_build_produces_only_the_hacs_zip(tmp_path: Path) -> None:
    archive = _build(tmp_path)
    assert list(tmp_path.glob("*.zip")) == [archive]


def test_only_the_licence_and_notice_travel_with_the_integration(
    tmp_path: Path,
) -> None:
    """Everything else would land in the user's custom_components directory."""

    hacs_zip = _build(tmp_path)
    with zipfile.ZipFile(hacs_zip) as archive:
        names = set(archive.namelist())
    assert {"LICENSE", "NOTICE"} <= names
    assert not {"PRIVACY.md", "SECURITY.md", "legal.md", "safety.md"} & names


def test_local_files_stay_out_of_hacs_archive(tmp_path, monkeypatch):
    builder = importlib.import_module("build_hacs_release")
    source = tmp_path / "custom_components" / builder.DOMAIN
    source.mkdir(parents=True)
    (source / "manifest.json").write_text("{}")
    (source / "local-trace.txt").write_text("local only")
    for name in builder.PACKAGE_METADATA:
        (tmp_path / name).write_text(name)
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run([git, "add", "custom_components/*/manifest.json", *builder.PACKAGE_METADATA],
                   cwd=tmp_path, check=True)
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    monkeypatch.setattr(builder, "COMPONENT_SRC", source)
    output = tmp_path / builder.HACS_ZIP_NAME
    builder.build_archive(output)
    with zipfile.ZipFile(output) as archive:
        assert set(archive.namelist()) == {"manifest.json", *builder.PACKAGE_METADATA}

    (source / "manifest.json").unlink()
    (source / "manifest.json").symlink_to(tmp_path / "NOTICE")
    with pytest.raises(ValueError, match="Unexpected link"):
        builder.build_archive(output)


def test_the_build_is_reproducible(tmp_path: Path) -> None:
    first = _build(tmp_path / "a").read_bytes()
    second = _build(tmp_path / "b").read_bytes()
    assert first == second


@pytest.mark.parametrize("same_destination", [False, True])
def test_overlapping_builds_have_independent_staging(monkeypatch, tmp_path, same_destination):
    builder = importlib.import_module("build_hacs_release")
    expected = _build(tmp_path / "expected").read_bytes()
    barrier = Barrier(2)
    staged = []
    original = builder._write_zip

    def write(archive):
        original(archive)
        staged.append(archive)
        barrier.wait(timeout=5)

    monkeypatch.setattr(builder, "_write_zip", write)
    outputs = [tmp_path / "a" / builder.HACS_ZIP_NAME,
               tmp_path / ("a" if same_destination else "b") / builder.HACS_ZIP_NAME]
    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(builder.build_archive, outputs))
    assert len(set(staged)) == 2
    assert all(not archive.parent.exists() for archive in staged)
    assert all(output.read_bytes() == expected for output in outputs)


def test_failed_build_preserves_existing_archive_and_removes_staging(monkeypatch, tmp_path):
    builder = importlib.import_module("build_hacs_release")
    output = _build(tmp_path)
    previous = output.read_bytes()

    def fail(archive):
        archive.write_bytes(b"partial")
        raise OSError("simulated output failure")

    monkeypatch.setattr(builder, "_write_zip", fail)
    with pytest.raises(OSError, match="simulated output failure"):
        builder.build_archive(output)
    assert output.read_bytes() == previous
    assert list(tmp_path.iterdir()) == [output]


def test_the_release_assets_describe_the_build(tmp_path: Path) -> None:
    from manifest_version import read_integration_version

    version = read_integration_version()
    zip_path = _build(tmp_path)
    sums = tmp_path / "SHA256SUMS"
    metadata = tmp_path / "build-metadata.json"
    sbom = tmp_path / "sbom.spdx.json"
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "write_release_assets.py"),
            "--zip",
            str(zip_path),
            "--tag",
            f"v{version}",
            "--repository",
            "example/ha-mennekes-amtron",
            "--sha256sums",
            str(sums),
            "--metadata",
            str(metadata),
            "--sbom",
            str(sbom),
        ],
        capture_output=True,
        check=False,
        text=True,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr

    payload = json.loads(metadata.read_text(encoding="utf-8"))
    assert payload["release_tag"] == f"v{version}"
    assert payload["integration_version"] == version
    assert payload["zip_entries"] > 10
    assert payload["zip_sha256"] == hashlib.sha256(zip_path.read_bytes()).hexdigest()

    document = json.loads(sbom.read_text(encoding="utf-8"))
    assert document["spdxVersion"] == "SPDX-2.3"
    packages = {package["name"] for package in document["packages"]}
    assert packages == {"ha-mennekes-amtron", "pymodbus[serial]"}
    versions = {package["name"]: package["versionInfo"] for package in document["packages"]}
    assert versions["pymodbus[serial]"] == ">=3.13.1"
    package_ids = {package["name"]: package["SPDXID"] for package in document["packages"]}
    assert len(document["relationships"]) == 2
    assert {
        (relation["spdxElementId"], relation["relationshipType"], relation["relatedSpdxElement"])
        for relation in document["relationships"]
    } == {
        (document["SPDXID"], "DESCRIBES", package_ids["ha-mennekes-amtron"]),
        (package_ids["ha-mennekes-amtron"], "DEPENDS_ON", package_ids["pymodbus[serial]"]),
    }

    lines = sums.read_text(encoding="utf-8").strip().splitlines()
    entries = dict(line.split("  ")[::-1] for line in lines)
    assert set(entries) == {zip_path.name, metadata.name, sbom.name}
    for name, digest in entries.items():
        assert digest == hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()


def test_the_integration_version_is_the_single_source(tmp_path: Path) -> None:
    from manifest_version import read_integration_version

    version = read_integration_version()
    versions = json.loads((ROOT / "project-versions.json").read_text(encoding="utf-8"))
    assert versions["integration_version"] == version
    assert f"## {version}" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert (ROOT / ".github" / "release-notes" / f"v{version}.md").is_file()


def test_only_the_service_contains_server_and_browser_assets(tmp_path):
    from build_service_app import app_files
    from hacs_package import PREFIX, SERVICE_ONLY

    app = app_files(ROOT)
    with zipfile.ZipFile(_build(tmp_path)) as archive:
        names = set(archive.namelist())
        assert archive.read("strings.json") == archive.read("translations/en.json")
        assert archive.read("device/service_runtime.py") == app[PREFIX + "device/service_runtime.py"]
    assert "smoke_modbus.py" not in names
    assets = {name.removeprefix(PREFIX) for name in app if name.endswith((".html", ".js", ".css"))}
    assert {"device/app_overview.html", "device/app_poll.js", "device/app_settings.css"} <= assets
    assert {"device/server.py", "device/service_http.py"} <= SERVICE_ONLY
    assert not names.intersection(assets | SERVICE_ONLY)
    assert all(PREFIX + name in app for name in SERVICE_ONLY)


def test_archive_matches_approved_tree_and_generates_english(tmp_path, monkeypatch):
    import build_hacs_release as builder
    import release_check

    executable = shutil.which("git")
    assert executable is not None

    def git(*args):
        subprocess.run([executable, *args], cwd=tmp_path, check=True)

    component = tmp_path / release_check.PREFIX
    for name in ("translations", "device"):
        (component / name).mkdir(parents=True)
    source = component / "strings.json"
    english = component / "translations/en.json"
    source.write_bytes(b'{"name":"Wallbox"}')
    english.write_bytes(b"{}")
    (component / "manifest.json").write_text("{}")
    (component / "device/server.py").write_text("# standalone only")
    for name in builder.PACKAGE_METADATA:
        (tmp_path / name).write_text(name)
    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "source")
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    monkeypatch.setattr(builder, "COMPONENT_SRC", component)
    monkeypatch.setattr(release_check, "ROOT", tmp_path)
    archive = tmp_path / builder.HACS_ZIP_NAME
    builder.build_archive(archive)
    assert english.read_bytes() == b"{}"
    expected = release_check.source_files("HEAD")
    assert expected["translations/en.json"] == source.read_bytes()
    assert "device/server.py" not in expected
    release_check.verify_archive(archive, expected)

    source.write_bytes(b'{"name":"Edited"}')
    builder.sync_english(component)
    assert english.read_bytes() == source.read_bytes()
    builder.build_archive(archive)
    with pytest.raises(ValueError, match="differs"):
        release_check.verify_archive(archive, release_check.source_files("HEAD"))
