#!/usr/bin/env python3
"""Local repository validation for ha-mennekes-amtron."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml
from check_git_privacy import private_email
from check_reporting import report_failures
from git_inventory import git, tracked_files
from hacs_package import HACS_ZIP_NAME

ROOT = Path(__file__).resolve().parents[1]
VERSION_CONFIG_PATH = ROOT / "project-versions.json"
COMPONENT = ROOT / "custom_components" / "mennekes_amtron_rtu"

REQUIRED_PATHS = (
    "LICENSE",
    "NOTICE",
    "PRIVACY.md",
    "README.md",
    "SECURITY.md",
    "SUPPORT.md",
    "CHANGELOG.md",
    "hacs.json",
    "project-versions.json",
    "pyproject.toml",
    "modbus_service/apparmor.txt",
    "requirements-dev.txt",
    "requirements-release.txt",
    "requirements-dev-min-ha.txt",
    "requirements-static.txt",
    "custom_components/mennekes_amtron_rtu/manifest.json",
    "custom_components/mennekes_amtron_rtu/quality_scale.yaml",
    "custom_components/mennekes_amtron_rtu/strings.json",
    "custom_components/mennekes_amtron_rtu/icons.json",
    "custom_components/mennekes_amtron_rtu/services.yaml",
    "custom_components/mennekes_amtron_rtu/blueprints/automation/mennekes_amtron_rtu",
    "docs/reference/blueprints.md",
    "custom_components/mennekes_amtron_rtu/translations/en.json",
    "custom_components/mennekes_amtron_rtu/translations/de.json",
    "docs/README.md",
    "docs/guide/README.md",
    "docs/guide/app-guide.md",
    "docs/guide/hardware.md",
    "docs/reference/charging-controls.md",
    "docs/reference/entities.md",
    "docs/guide/troubleshooting.md",
    "docs/reference/automations.md",
    "docs/safety.md",
    "docs/legal.md",
    ".github/workflows/validate.yml",
    ".github/workflows/release.yml",
    ".github/workflows/codeql.yml",
    ".github/dependabot.yml",
    "scripts/apply_repo_settings.py",
    ".github/ISSUE_TEMPLATE/config.yml",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
    ".github/ISSUE_TEMPLATE/support_question.yml",
)
ISSUE_FORMS = (
    "bug_report.yml",
    "feature_request.yml",
    "support_question.yml",
)

FORBIDDEN_TRACKED_DIRS = ("__pycache__", ".venv", ".release", "htmlcov")
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"ssh-rsa AAAA"),
    re.compile(r"""\bpassword\s*=\s*["'][^"']+["']"""),
    # A real by-id path carries the adapter's serial number.
    re.compile(r"/dev/serial/by-id/usb-[A-Za-z0-9_.-]{12,}"),
)
TEXT_SUFFIXES = {
    ".cjs", ".css", ".html", ".in", ".js", ".json", ".md", ".py",
    ".toml", ".txt", ".yaml", ".yml",
}
# The files that define or exercise the patterns above necessarily contain
# them; every other file must not.
SECRET_PATTERN_SOURCES = {
    "scripts/check_repo.py",
    "tests/test_privacy_security.py",
    "tests/test_flow_serial.py",
}
SHA_PINNED_USES = re.compile(r"uses: [^@\s]+@(?P<ref>[^\s]+)")
VOLUPTUOUS_IMPORT = re.compile(r"^(?:import voluptuous|from voluptuous)\b")

# Keep the allowed direct packages separate from their version pins. A paired
# requirements-dev.in would make Dependabot treat the .txt as pip-compile output.
DIRECT_VALIDATION_DEPENDENCIES = frozenset(
    {"mypy", "pymodbus", "pytest", "pytest-cov", "pytest-xdist"}
)
REQUIREMENTS_LOCKS = ("requirements-dev.txt", "requirements-dev-min-ha.txt")
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")


def _load_version_config() -> dict[str, str]:
    data = json.loads(VERSION_CONFIG_PATH.read_text(encoding="utf-8"))
    required_keys = {
        "min_homeassistant",
        "python",
        "pymodbus_minimum",
        "amtron_modbus_layout",
        "integration_version",
    }
    missing = sorted(required_keys.difference(data))
    if missing:
        raise RuntimeError(
            f"project-versions.json is missing keys: {', '.join(missing)}"
        )
    return {key: str(data[key]) for key in required_keys}


VERSION_CONFIG = _load_version_config()


def main() -> int:
    """Run every repository check."""

    failures: list[str] = []
    failures.extend(check_required_paths())
    try:
        tracked = tracked_files(ROOT)
        sources = source_files(tracked)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return report_failures(["cannot inspect repository files"])
    failures.extend(check_tracked_runtime_artifacts(tracked))
    failures.extend(check_json_files(sources))
    failures.extend(check_release_metadata())
    failures.extend(check_service_distribution())
    failures.extend(check_hacs_metadata())
    failures.extend(check_direct_dependency_locks())
    failures.extend(check_schema_library(sources))
    failures.extend(check_github_automation())
    failures.extend(check_issue_templates())
    failures.extend(check_release_jobs())
    failures.extend(check_hardware_document())
    failures.extend(check_secrets(sources))
    failures.extend(check_python_compile(tracked))
    return report_failures(failures, "Repository checks passed")


def check_required_paths() -> list[str]:
    """Every file the project promises has to exist."""

    return [
        f"missing required path: {rel}"
        for rel in REQUIRED_PATHS
        if not (ROOT / rel).exists()
    ]


def source_files(tracked: list[Path]) -> list[Path]:
    """Include new local sources, but skip ignored build output and caches."""
    others = git(ROOT, "ls-files", "-z", "--others", "--exclude-standard")
    paths = [*tracked, *(Path(os.fsdecode(name)) for name in others.split(b"\0") if name)]
    return sorted(ROOT / path for path in paths if path.suffix in TEXT_SUFFIXES)


def check_tracked_runtime_artifacts(paths: list[Path]) -> list[str]:
    """Build and cache directories must not live inside the package."""
    directories: set[Path] = set()
    for path in paths:
        for index, part in enumerate(path.parts):
            if part in FORBIDDEN_TRACKED_DIRS:
                directories.add(Path(*path.parts[: index + 1]))
    return [
        f"runtime artifact directory is tracked: {path}"
        for path in sorted(directories)
    ]


def check_json_files(sources: list[Path]) -> list[str]:
    """Every tracked JSON file has to parse."""

    failures: list[str] = []
    for path in sources:
        if path.suffix != ".json":
            continue
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            failures.append(f"invalid JSON in {_relative(path)}: {err}")
    return failures


def check_release_metadata() -> list[str]:
    """The manifest version is the single release version."""

    manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
    failures: list[str] = []
    expected = VERSION_CONFIG["integration_version"]
    if manifest.get("domain") != COMPONENT.name:
        failures.append("manifest.json domain must match the integration directory")
    if manifest.get("version") != expected:
        failures.append(
            f"manifest.json version {manifest.get('version')!r} does not match "
            f"project-versions.json {expected!r}"
        )
    minimum = VERSION_CONFIG["pymodbus_minimum"]
    if f"pymodbus[serial]>={minimum}" not in manifest.get("requirements", []):
        failures.append(f"manifest.json must declare pymodbus[serial]>={minimum}")
    if "quality_scale" in manifest:
        # A tier in the manifest reads as awarded.
        failures.append("manifest.json must not declare a quality scale")
    if manifest.get("codeowners") != ["@memphi2"]:
        failures.append("manifest.json must name the public integration maintainer")
    if manifest.get("iot_class") != "local_polling":
        failures.append("manifest.json iot_class must stay local_polling")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if f"## {expected}" not in changelog:
        failures.append(f"CHANGELOG.md has no section for release {expected}")
    return failures


def check_service_distribution() -> list[str]:
    """Keep app metadata consistent and satisfy HA's independent minimum."""
    from packaging.version import Version
    from release_version import DEFAULT_REPOSITORY
    from service_inputs import minimum_service_version, release_info

    try:
        info = release_info(DEFAULT_REPOSITORY, f"v{VERSION_CONFIG['integration_version']}")
        if Version(info["version"]) < Version(minimum_service_version()):
            return ["service distribution metadata: app version is below the integration minimum"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [f"service distribution metadata: {error}"]
    return []


def check_hacs_metadata() -> list[str]:
    """HACS metadata has to agree with the supported Home Assistant range."""

    hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    failures: list[str] = []
    if hacs.get("homeassistant") != VERSION_CONFIG["min_homeassistant"]:
        failures.append(
            "hacs.json homeassistant must match project-versions.json "
            f"{VERSION_CONFIG['min_homeassistant']}"
        )
    manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
    if hacs.get("name") != manifest.get("name"):
        failures.append(
            f"hacs.json name {hacs.get('name')!r} and manifest.json name "
            f"{manifest.get('name')!r} disagree; both are shown to users"
        )
    if hacs.get("filename") != HACS_ZIP_NAME:
        failures.append(f"hacs.json filename must match {HACS_ZIP_NAME}")
    if not hacs.get("zip_release"):
        failures.append("hacs.json must keep zip_release enabled")
    return failures


def check_direct_dependency_locks() -> list[str]:
    """Check direct pins once per HA matrix entry, ignoring comments."""
    from packaging.requirements import InvalidRequirement, Requirement
    from packaging.utils import canonicalize_name

    failures = [
        f"{path.name} selects pip-compile in Dependabot; keep direct pins in "
        "the requirements .txt files without a .in source."
        for path in sorted(ROOT.glob("requirements*.in"))
    ]
    for rel in REQUIREMENTS_LOCKS:
        pins: dict[str, Requirement] = {}
        for number, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), 1):
            if not (text := line.partition("#")[0].strip()):
                continue
            try:
                requirement = Requirement(text)
            except InvalidRequirement:
                failures.append(f"{rel}:{number} invalid requirement")
                continue
            name = canonicalize_name(requirement.name)
            specs = list(requirement.specifier)
            if (
                len(specs) != 1 or specs[0].operator != "==" or "*" in specs[0].version
                or requirement.marker or name in pins
            ):
                failures.append(f"{rel}:{number} must pin {name} exactly once")
            pins[name] = requirement
        if extra := sorted(pins.keys() - DIRECT_VALIDATION_DEPENDENCIES):
            failures.append(
                f"{rel} pins {', '.join(extra)}, outside the direct validation "
                "dependencies. Home Assistant resolves the rest."
            )
        if rel == "requirements-dev-min-ha.txt":
            expected = f"pymodbus[serial]=={VERSION_CONFIG['pymodbus_minimum']}"
            if str(pins.get("pymodbus")) != expected:
                failures.append(f"{rel} must pin {expected}")
        elif "pymodbus" not in pins:
            failures.append(f"{rel} must pin pymodbus")
    return failures


def check_schema_library(sources: list[Path]) -> list[str]:
    """The integration validates with probatio, not with voluptuous.

    Home Assistant replaced voluptuous with probatio in 2026.9 and types its
    own flow and service signatures against probatio from 2026.10. It still
    aliases ``voluptuous`` onto probatio for compatibility, so importing the
    old name happens to work -- but only because Home Assistant is imported
    first, and it leaves ``mypy --strict`` unable to see that the two are the
    same class. Importing probatio directly is what Core itself does.
    """

    failures: list[str] = []
    for path in sources:
        if path.suffix != ".py":
            continue
        for number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if VOLUPTUOUS_IMPORT.match(line.strip()):
                failures.append(
                    f"{_relative(path)}:{number} imports voluptuous; Home "
                    "Assistant's own API is typed against probatio, which it "
                    "installs itself"
                )
    return failures


def check_github_automation() -> list[str]:
    """CI has to stay pinned, reproducible and aligned with the versions."""

    failures: list[str] = []
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    if not workflows:
        return ["no GitHub workflow is tracked"]
    for path in workflows:
        text = path.read_text(encoding="utf-8")
        if "ubuntu-latest" in text:
            failures.append(f"{_relative(path)} must pin a runner, not ubuntu-latest")
        for match in SHA_PINNED_USES.finditer(text):
            ref = match.group("ref")
            if not FULL_SHA.match(ref):
                failures.append(
                    f"{_relative(path)} uses an action pinned to {ref!r} "
                    "instead of a 40-character commit SHA"
                )
    validate = (ROOT / ".github" / "workflows" / "validate.yml").read_text(
        encoding="utf-8"
    )
    failures.extend(
        f"validate.yml does not pin {key} {VERSION_CONFIG[key]}"
        for key in ("min_homeassistant", "python") if VERSION_CONFIG[key] not in validate
    )
    if 'homeassistant: "latest"' not in validate:
        failures.append("validate.yml must resolve the latest stable Home Assistant")
    if 'check_ha_channel.py --expected "$HA_TARGET"' not in validate:
        failures.append("validate.yml must verify both installed HA targets after dependency resolution")
    # The early-warning job deliberately resolves the newest pre-release
    # instead of pinning one, so that it never ends up testing a beta that a
    # later release has already superseded.
    if "--pre --upgrade homeassistant" not in validate:
        failures.append(
            "validate.yml must let the next-ha job resolve the newest "
            "pre-release with 'pip install --pre --upgrade homeassistant' "
            "rather than pinning a version that goes stale"
        )
    # The typing gate only matches the annotations of one Home Assistant, so
    # the minimum entry has to say so explicitly rather than drift into
    # skipping it by accident.
    if "--skip-typing" not in validate:
        failures.append(
            "validate.yml must run the minimum matrix entry with "
            "--skip-typing: Home Assistant's own annotations moved from "
            "voluptuous to probatio and cannot both be satisfied"
        )
    dependabot = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    failures.extend(
        f"dependabot.yml does not cover {ecosystem}"
        for ecosystem in ("github-actions", "pip")
        if f'package-ecosystem: "{ecosystem}"' not in dependabot
    )
    return failures


def check_release_jobs() -> list[str]:
    """Keep the release gate aligned with the main workflow jobs."""
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    match = re.search(r"""if .* == validate[.]yml .*then\s+required='(.*?)'""", release)
    if not match:
        return ["Missing release gate for validate.yml"]
    required = json.loads(match[1])
    if not required:
        return ["Release requires no validation jobs"]
    workflow = yaml.safe_load((ROOT / ".github/workflows/validate.yml").read_text())
    names = set()
    for key, job in workflow["jobs"].items():
        template = job.get("name", key)
        matrix = job.get("strategy", {}).get("matrix", {})
        for row in matrix.get("include", [{}]):
            name = template
            for field, value in row.items():
                name = name.replace("${{ matrix." + field + " }}", str(value))
            names.add(name)
    return [f"validate.yml has no job {name!r}" for name in required if name not in names]


def check_hardware_document() -> list[str]:
    """The hardware guide states facts that have to stay sourced.

    It mixes what the Modbus specification says with what the installation
    manual says, and this project does not have the manual. The markers are
    what keeps a later edit from quietly turning a guess into a claim.
    """

    text = (ROOT / "docs" / "guide" / "hardware.md").read_text(encoding="utf-8")
    failures: list[str] = [
        f"docs/guide/hardware.md must keep {phrase!r}"
        for phrase in (
            "**(Spec)**",
            "**(Manual)**",
            "Have an electrician do the work",
            "bank S1, DIP 4 and DIP 5",
            "Modbus RTU allows exactly one master",
        )
        if phrase not in text
    ]
    if "XG1" not in text:
        failures.append(
            "docs/guide/hardware.md must document the XG1 downgrade input"
        )
    return failures


def check_issue_templates() -> list[str]:
    """Issue reports have to ask for what an analysis actually needs.

    Without the control mode, the register layout and the state of the bus,
    a report about this integration cannot be acted on, so the forms are
    checked for those fields instead of only for their existence.
    """

    directory = ROOT / ".github" / "ISSUE_TEMPLATE"
    failures: list[str] = []

    config = (directory / "config.yml").read_text(encoding="utf-8")
    if "blank_issues_enabled: false" not in config:
        failures.append(".github/ISSUE_TEMPLATE/config.yml must disable blank issues")

    required_fields = {
        "bug_report.yml": (
            "integration_version",
            "home_assistant_version",
            "modbus_layout",
            "control_mode",
            "diagnostics",
        ),
        "support_question.yml": ("integration_version", "control_mode"),
        "feature_request.yml": ("registers",),
    }
    for name in ISSUE_FORMS:
        text = (directory / name).read_text(encoding="utf-8")
        if "name:" not in text or "body:" not in text:
            failures.append(f".github/ISSUE_TEMPLATE/{name} is not an issue form")
            continue
        failures.extend(
            f".github/ISSUE_TEMPLATE/{name} must ask for {field}"
            for field in required_fields[name]
            if f"id: {field}" not in text
        )
    return failures


def check_secrets(sources: list[Path]) -> list[str]:
    """No tracked text file may carry a key or an identifying device path."""

    failures: list[str] = []
    for path in sources:
        raw = path.read_bytes()
        if private_email(raw) or private_email(path.relative_to(ROOT).as_posix().encode()):
            failures.append("private email in repository source or filename")
            continue
        if _relative(path) in SECRET_PATTERN_SOURCES:
            continue
        text = raw.decode("utf-8", errors="ignore")
        if any(pattern.search(text) for pattern in SECRET_PATTERNS):
            failures.append(f"{_relative(path)} contains a secret or identifying value")
    return failures


def check_python_compile(tracked: list[Path]) -> list[str]:
    """Every tracked Python file has to compile."""

    failures = []
    for path in tracked:
        if path.suffix != ".py":
            continue
        try:
            compile((ROOT / path).read_bytes(), str(path), "exec", dont_inherit=True)
        except (OSError, SyntaxError, ValueError) as err:
            failures.append(f"{path}: {err}")
    return failures


def _relative(path: Path) -> str:
    return str(path.relative_to(ROOT))


if __name__ == "__main__":
    sys.exit(main())
