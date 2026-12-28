"""Stable-channel identity and focused API regression checks."""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from scripts.check_deprecations import source_issues
from scripts.check_ha_channel import main as check_ha
from scripts.check_ha_channel import validate_release


@pytest.mark.parametrize("installed", ["2026.10.0", "2026.11.0b1"])
def test_stable_job_rejects_old_or_preview_installs(installed):
    with pytest.raises(ValueError, match="latest stable"):
        validate_release({"tag_name": "2026.10.4", "draft": False, "prerelease": False}, installed)


def test_stable_job_accepts_exact_stable_and_rejects_draft_metadata():
    release = {"tag_name": "2026.10.4", "draft": False, "prerelease": False}
    validate_release(release, "2026.10.4")
    with pytest.raises(ValueError, match="latest stable"):
        validate_release(release | {"draft": True}, "2026.10.4")


@pytest.mark.parametrize("source", [
    "import asyncio as aio\naio.iscoroutinefunction(f)",
    "from datetime import datetime as dt\ndt.utcnow()",
    "entry.async_forward_entry_setup()",
    "import warnings\nwarnings.simplefilter('ignore')",
    "import warnings\nwarnings.filterwarnings('ignore', category=DeprecationWarning)",
    "import pytest\npytest.mark.filterwarnings('ignore::DeprecationWarning')",
])
def test_obsolete_apis_and_suppressed_warnings_fail(source):
    assert source_issues(source)


def test_prose_test_vectors_and_unrelated_warnings_are_not_deprecations():
    assert not source_issues('text = "datetime.utcnow()"\n# asyncio.iscoroutinefunction(f)')
    assert not source_issues("from homeassistant.util import dt\ndt.utcnow()")
    assert not source_issues("import warnings\nwarnings.simplefilter('ignore', UserWarning)")


def test_required_matrix_is_minimum_and_dynamic_latest_only():
    workflow = "validate.yml"
    jobs = yaml.safe_load((Path(".github/workflows") / workflow).read_text())["jobs"]
    entries = jobs["validate"]["strategy"]["matrix"]["include"]
    assert [entry["name"] for entry in entries] == ["min-ha", "latest-ha"]
    assert entries[0]["homeassistant"] == "2026.9.0"
    assert entries[0]["validate-arguments"] == "--skip-typing"
    assert entries[1]["homeassistant"] == "latest"
    assert entries[1]["validate-arguments"] == ""
    commands = "\n".join(step.get("run", "") for step in jobs["validate"]["steps"])
    assert "--pre" not in commands
    assert "--upgrade homeassistant" in commands
    assert commands.index('check_ha_channel.py --expected "$HA_TARGET"') > commands.index("pip check")
    assert "latest-stable-ha" not in jobs
    assert "check_validate.py --runtime-only" in commands
    assert "check_validate.py --static-only" in str(jobs["dependabot"])
    assert "-r requirements-dev.txt" not in str(jobs["dependabot"])
    assert "-r requirements-static.txt" in str(jobs["dependabot"])
    assert "strategy" not in jobs["dependabot"]
    assert [name for name, job in jobs.items() if "node --test tests/*.test.cjs" in str(job)] == ["dependabot"]
    assert "check_validate.py --runtime-only" in str(jobs["next-ha"])
    assert "fetch-depth" not in str(jobs["validate"])
    assert "fetch-depth" not in str(jobs["next-ha"])


def test_one_monthly_trigger_and_no_unconditional_maintenance_jobs():
    workflows = [yaml.safe_load(path.read_text()) for path in Path(".github/workflows").glob("*.yml")]
    assert [item for workflow in workflows for item in workflow[True].get("schedule", [])] == [
        {"cron": "43 5 10 * *"},
    ]
    jobs = yaml.safe_load(Path(".github/workflows/validate.yml").read_text())["jobs"]
    for name, job in jobs.items():
        if name != "ha-release":
            assert job["needs"] == "ha-release"
            assert "needs.ha-release.outputs.changed == 'true'" in job["if"]
    preview = jobs["next-ha"]
    assert "workflow_dispatch" in preview["if"]
    assert "ref=dev" in str(preview)
    assert not preview.get("continue-on-error")
    assert "--pre --upgrade homeassistant" in str(preview)
    assert "--upgrade homeassistant" in str(jobs["runtime-soak"])
    for job in ("runtime-soak", "runtime-steady"):
        assert "check_ha_channel.py" in str(jobs[job])
        assert "^pytest==" in str(jobs[job])
        assert "-r requirements-dev.txt" not in str(jobs[job])


@pytest.mark.parametrize("installed", ["2026.9.0", "2026.10.4"])
def test_minimum_identity_is_checked_without_network(monkeypatch, installed):
    from scripts import check_ha_channel

    monkeypatch.setattr(check_ha_channel, "version", lambda _package: installed)
    def no_network(*_args, **_kwargs):
        pytest.fail("The fixed minimum does not need a release API request")
    monkeypatch.setattr(check_ha_channel.subprocess, "run", no_network)
    assert check_ha(["--expected", "2026.9.0"]) == int(installed != "2026.9.0")


def test_ci_cancels_only_superseded_prs_and_serializes_release_publication():
    validate = yaml.safe_load(Path(".github/workflows/validate.yml").read_text())
    release = yaml.safe_load(Path(".github/workflows/release.yml").read_text())
    assert validate["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    assert "github.run_id" in validate["concurrency"]["group"]
    assert release["concurrency"]["cancel-in-progress"] is False
    assert "github.event.inputs.tag || github.ref_name" in release["concurrency"]["group"]
    for workflow in (validate, release):
        assert all(job.get("timeout-minutes", 0) > 0 for job in workflow["jobs"].values())


def test_tag_release_jobs_cannot_share_dependency_caches():
    """A moved tag must not feed cached executables to a privileged publisher."""

    release = yaml.safe_load(Path(".github/workflows/release.yml").read_text())
    assert release["env"]["PIP_NO_CACHE_DIR"] == "1"
    steps = [step for job in release["jobs"].values() for step in job["steps"]]
    assert any(step.get("uses", "").startswith("actions/setup-python@") for step in steps)
    for step in steps:
        assert not step.get("uses", "").startswith("actions/cache")
        if step.get("uses", "").startswith("actions/setup-python@"):
            assert not step.get("with", {}).get("cache")


@pytest.mark.parametrize(("mode", "status", "checks"), [
    ("--install", 0, 1),
    ("--install-only", 0, 0),
    ("--install-only", 1, 0),
    ("--install", 1, 0),
])
def test_pin_install_checks_only_after_success_unless_deferred(monkeypatch, mode, status, checks):
    from scripts import check_pymodbus_pin as gate

    check = Mock(return_value=[])
    monkeypatch.setattr(sys, "argv", ["check_pymodbus_pin.py", mode])
    monkeypatch.setattr(gate, "install_runtime", lambda: status)
    monkeypatch.setattr(gate, "check_pin", check)
    assert gate.main() == status
    assert check.call_count == checks


def test_deferred_pin_verification_always_runs_in_runtime_gate():
    for workflow in ("validate.yml", "release.yml"):
        jobs = yaml.safe_load((Path(".github/workflows") / workflow).read_text())["jobs"]
        for job in jobs.values():
            for step in job["steps"]:
                if "check_pymodbus_pin.py --install-only" in step.get("run", ""):
                    assert "check_validate.py --runtime-only" in str(job)


@pytest.mark.parametrize(("event", "previous", "changed"), [
    ("schedule", "", True),
    ("schedule", "2026-11-10T05:43:00Z", True),
    ("schedule", "2026-12-10T05:43:00Z", False),
    ("pull_request", "2026-12-10T05:43:00Z", True),
    ("push", "2026-12-10T05:43:00Z", True),
    ("workflow_dispatch", "2026-12-10T05:43:00Z", True),
])
def test_monthly_gate_uses_latest_success_and_core_python(tmp_path, event, previous, changed):
    job = yaml.safe_load(Path(".github/workflows/validate.yml").read_text())["jobs"]["ha-release"]
    output = tmp_path / "output"
    output.touch()
    stub = """gh() {
        case "$2" in
            */releases/latest) echo '{"tag_name":"2026.12.1","published_at":"2026-12-02T18:00:00Z"}' ;;
            *status=success*) echo "$PREVIOUS" ;;
            */.python-version?ref=2026.12.1) echo 3.15.2 ;;
            *) exit 1 ;;
        esac
    }
    """
    subprocess.run(["/bin/bash", "-ec", stub + job["steps"][0]["run"]], check=True, env={
        **os.environ, "GITHUB_EVENT_NAME": event, "GITHUB_REPOSITORY": "example/test",
        "GITHUB_OUTPUT": str(output), "PREVIOUS": previous,
    })
    assert output.read_text().splitlines() == (["changed=true", "python=3.15"] if changed else [])
