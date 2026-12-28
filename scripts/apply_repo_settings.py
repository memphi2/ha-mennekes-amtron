"""Configure direct pushes to main with release checks enforced at publication."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

from release_version import DEFAULT_REPOSITORY

MAIN_PROTECTION = {
    "required_status_checks": None,
    "required_pull_request_reviews": None,
    "restrictions": None,
    "enforce_admins": True,
    "allow_force_pushes": False,
    "allow_deletions": False,
}

REPOSITORY_SETTINGS = {
    "has_issues": True,
    "has_wiki": False,
    "has_projects": False,
    "allow_squash_merge": True,
    "allow_merge_commit": True,
    "allow_rebase_merge": True,
    "allow_auto_merge": False,
    "delete_branch_on_merge": True,
}


@dataclass(frozen=True)
class Step:
    """One GitHub API call that enforces part of the configuration."""

    name: str
    method: str
    path: str
    body: object | None = None


def steps(repository: str) -> list[Step]:
    """Return every configuration step, in the order it should be applied."""

    return [
        Step(
            "Repository settings",
            "PATCH",
            f"repos/{repository}",
            REPOSITORY_SETTINGS,
        ),
        Step(
            "Dependabot vulnerability alerts",
            "PUT",
            f"repos/{repository}/vulnerability-alerts",
        ),
        Step(
            "Disable automated Dependabot pull requests",
            "DELETE",
            f"repos/{repository}/automated-security-fixes",
        ),
        Step(
            "Private vulnerability reporting",
            "PUT",
            f"repos/{repository}/private-vulnerability-reporting",
        ),
        Step(
            "Secret scanning and push protection",
            "PATCH",
            f"repos/{repository}",
            {
                "security_and_analysis": {
                    "secret_scanning": {"status": "enabled"},
                    "secret_scanning_push_protection": {"status": "enabled"},
                }
            },
        ),
        Step(
            "Branch protection for main",
            "PUT",
            f"repos/{repository}/branches/main/protection",
            MAIN_PROTECTION,
        ),
    ]


def main(argv: list[str] | None = None) -> int:
    """Print or apply the repository configuration."""

    parser = argparse.ArgumentParser()
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually change the repository. Without it, nothing is sent.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Read live branch protection and report drift; change nothing.",
    )
    args = parser.parse_args(argv)
    if args.check:
        if args.apply:
            parser.error("--check and --apply are mutually exclusive")
        return _check_protection(args.repository)

    for step in steps(args.repository):
        if not args.apply:
            _write(f"would apply: {step.name}")
            continue
        error = _run(step)
        if error is None:
            _write(f"applied: {step.name}")
        else:
            sys.stderr.write(f"FAIL: {step.name}: {error}\n")
            return 1

    if not args.apply:
        _write("\nNothing was sent. Re-run with --apply.")
        return 0
    return 0


def _run(step: Step) -> str | None:
    body = step.body
    command = ["gh", "api", "-X", step.method, step.path]
    stdin = None
    if body is not None:
        command.extend(["--input", "-"])
        stdin = json.dumps(body)
    result = subprocess.run(
        command,
        capture_output=True,
        check=False,
        input=stdin,
        text=True,
    )
    if result.returncode == 0:
        return None
    return _message(result.stdout) or result.stderr.strip() or "failed"


def _read_protection(path: str) -> tuple[dict[str, Any], str | None]:
    result = subprocess.run(
        ["gh", "api", path], capture_output=True, check=False, text=True
    )
    if result.returncode:
        return {}, _message(
            result.stdout
        ) or result.stderr.strip() or "Cannot read existing branch protection"
    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        return {}, "Invalid branch-protection response"
    return data, None


def _check_protection(repository: str) -> int:
    current, error = _read_protection(
        f"repos/{repository}/branches/main/protection"
    )
    if error:
        sys.stderr.write(f"FAIL: {error}\n")
        return 1
    for key, expected in MAIN_PROTECTION.items():
        actual = current.get(key)
        if isinstance(expected, bool) and isinstance(actual, dict):
            actual = actual.get("enabled")
        if actual is not expected:
            _write(f"Branch protection differs for {key}")
            return 1
    _write("Main accepts direct pushes and rejects force pushes and deletion")
    return 0


def _message(output: str) -> str:
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        return ""
    message = payload.get("message") if isinstance(payload, dict) else None
    return str(message) if message else ""


def _write(line: str) -> None:
    sys.stdout.write(f"{line}\n")


if __name__ == "__main__":
    sys.exit(main())
