"""Direct pushes stay enabled while destructive updates remain blocked."""

from __future__ import annotations

import json
from subprocess import CompletedProcess

import pytest

from scripts import apply_repo_settings as settings


def test_policy_allows_direct_pushes_and_keeps_alerts_without_bot_prs():
    steps = {step.path: step for step in settings.steps("owner/repo")}
    protection = steps["repos/owner/repo/branches/main/protection"]
    assert protection.method == "PUT"
    assert protection.body == {
        "required_status_checks": None,
        "required_pull_request_reviews": None,
        "restrictions": None,
        "enforce_admins": True,
        "allow_force_pushes": False,
        "allow_deletions": False,
    }
    assert steps["repos/owner/repo/vulnerability-alerts"].method == "PUT"
    assert steps["repos/owner/repo/automated-security-fixes"].method == "DELETE"


@pytest.mark.parametrize("drift", [None, *settings.MAIN_PROTECTION])
def test_check_reads_protection_without_writing(monkeypatch, drift):
    current = {
        "enforce_admins": {"enabled": True},
        "allow_force_pushes": {"enabled": False},
        "allow_deletions": {"enabled": False},
    }
    if drift:
        current[drift] = {"enabled": drift != "enforce_admins"}
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return CompletedProcess(command, 0, json.dumps(current), "")

    monkeypatch.setattr(settings.subprocess, "run", run)
    assert settings.main(["--check", "--repository", "owner/repo"]) == int(bool(drift))
    assert calls == [["gh", "api", "repos/owner/repo/branches/main/protection"]]


def test_apply_reports_any_failed_protection_as_failure(monkeypatch):
    monkeypatch.setattr(
        settings, "_run", lambda step: "denied" if step.body == settings.MAIN_PROTECTION else None
    )
    assert settings.main(["--apply"]) == 1
