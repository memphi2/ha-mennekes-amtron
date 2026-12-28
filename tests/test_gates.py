"""Check validation commands and exercise their rules with broken inputs."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))


@pytest.mark.parametrize("flags", [[], ["--skip-typing"], ["--static-only"], ["--runtime-only"]])
def test_validation_commands_for_both_home_assistant_versions(
    monkeypatch: pytest.MonkeyPatch, flags: list[str]
) -> None:
    import check_validate

    commands = [
        ("scripts/check_repo.py",),
        ("scripts/check_legal_audit.py",),
        ("scripts/check_quality_scale.py",),
        ("-m", "ruff", "check", "."),
        ("scripts/check_deprecations.py",),
        ("scripts/check_register_map.py",),
        ("scripts/check_pymodbus_pin.py",),
        ("scripts/check_coverage.py",),
        ("scripts/check_typing.py",),
    ]
    if "--static-only" in flags:
        commands = commands[:5]
    if "--runtime-only" in flags:
        commands = commands[5:]
    run = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", ["check_validate.py", *flags])
    assert check_validate.main() == 0
    assert run.call_args_list == [
        call((sys.executable, *args), cwd=ROOT, check=False)
        for args in (commands[:-1] if "--skip-typing" in flags else commands)
    ]

    run.reset_mock()
    run.return_value.returncode = 7
    assert check_validate.main() == 7
    assert run.call_count == 1


def test_the_coverage_ratchet_stays_above_the_platinum_target() -> None:
    import check_coverage

    assert check_coverage.MINIMUM_COVERAGE >= 99


def test_the_requirement_gate_accepts_a_minimum_below_the_core_pin() -> None:
    import check_pymodbus_pin

    operator, minimum = check_pymodbus_pin.manifest_requirement()
    assert operator == ">="
    core = check_pymodbus_pin.core_version()
    assert core is not None
    assert check_pymodbus_pin._as_tuple(core) >= check_pymodbus_pin._as_tuple(minimum)
    assert check_pymodbus_pin.check_pin() == []


def test_the_requirement_gate_rejects_an_exact_pin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import check_pymodbus_pin

    monkeypatch.setattr(
        check_pymodbus_pin, "manifest_requirement", lambda: ("==", "3.13.1")
    )
    failures = check_pymodbus_pin.check_pin()
    assert any("not an exact pin" in failure or "'>='" in failure for failure in failures)


def test_the_requirement_gate_rejects_a_minimum_above_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import check_pymodbus_pin

    monkeypatch.setattr(
        check_pymodbus_pin, "manifest_requirement", lambda: (">=", "99.0.0")
    )
    failures = check_pymodbus_pin.check_pin()
    assert any("below the declared minimum" in failure for failure in failures)


def test_the_requirement_gate_rejects_testing_an_older_library_than_core(monkeypatch):
    import check_pymodbus_pin

    monkeypatch.setattr(check_pymodbus_pin, "core_version", lambda: "3.14.0")
    monkeypatch.setattr(check_pymodbus_pin, "version", lambda _name: "3.13.1")
    failures = check_pymodbus_pin.check_pin()
    assert any("differs from Home Assistant" in failure for failure in failures)


def test_runtime_install_uses_the_selected_ha_pin_and_constraints(monkeypatch):
    from types import SimpleNamespace

    import check_pymodbus_pin

    calls = []
    monkeypatch.setattr(check_pymodbus_pin, "core_version", lambda: "3.14.0")

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(check_pymodbus_pin.subprocess, "run", run)
    assert check_pymodbus_pin.install_runtime() == 0
    assert "pymodbus==3.14.0" in calls[0]
    assert "pymodbus[serial]>=3.13.1" in calls[0]
    assert calls[0][-2] == "--constraint"
    assert calls[0][-1].endswith("package_constraints.txt")


def test_the_requirement_gate_needs_a_pymodbus_requirement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import check_pymodbus_pin

    monkeypatch.setattr(check_pymodbus_pin, "manifest_requirement", lambda: None)
    assert check_pymodbus_pin.check_pin() == [
        "manifest.json does not declare a pymodbus requirement"
    ]


def test_the_release_tag_gate_compares_against_the_manifest(monkeypatch: pytest.MonkeyPatch) -> None:
    import check_release_tag
    from manifest_version import read_integration_version

    version = read_integration_version()
    assert check_release_tag.check_tag(f"v{version}") == []
    assert check_release_tag.check_tag(version) != []
    assert check_release_tag.check_tag("v9.9.9") != []
    monkeypatch.setattr(check_release_tag, "read_integration_version", lambda: "1.2.0b1")
    assert check_release_tag.check_tag("v1.2.0b1") != []


def test_the_reporting_helper_separates_success_from_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from check_reporting import report_failures

    assert report_failures([], "fine") == 0
    assert capsys.readouterr().out == "fine\n"
    assert report_failures(["broken"]) == 1
    assert "FAIL: broken" in capsys.readouterr().err


def test_the_register_gate_notices_a_missing_translation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import check_register_map

    payload = json.loads(
        (check_register_map.COMPONENT / "strings.json").read_text(encoding="utf-8")
    )
    payload["entity"]["sensor"].pop("authorization_status")
    monkeypatch.setattr(
        check_register_map, "_translation_payloads", lambda: {"en": payload}
    )
    failures = check_register_map.check_entity_translations()
    assert any("authorization_status has no translation" in failure for failure in failures)


def test_the_register_gate_notices_a_missing_enum_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import check_register_map

    payload = json.loads(
        (check_register_map.COMPONENT / "strings.json").read_text(encoding="utf-8")
    )
    payload["entity"]["sensor"]["authorization_status"]["state"].pop("authorized")
    payload["entity"]["sensor"]["authorization_status"]["state"]["made_up"] = "x"
    monkeypatch.setattr(
        check_register_map, "_translation_payloads", lambda: {"en": payload}
    )
    failures = check_register_map.check_enum_states()
    assert any("misses state(s) authorized" in failure for failure in failures)
    assert any("unknown state(s) made_up" in failure for failure in failures)


def test_the_typing_gate_covers_every_module() -> None:
    import check_typing

    targets = set(check_typing.strict_targets())
    assert "custom_components/mennekes_amtron_rtu/service_control.py" in targets
    assert "custom_components/mennekes_amtron_rtu/device/registers.py" in targets
    assert "scripts/check_repo.py" in targets


def test_the_repository_gate_requires_usable_issue_forms(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import check_repo

    assert check_repo.check_issue_templates() == []

    directory = tmp_path / ".github" / "ISSUE_TEMPLATE"
    directory.mkdir(parents=True)
    (directory / "config.yml").write_text("blank_issues_enabled: true\n", encoding="utf-8")
    for name in check_repo.ISSUE_FORMS:
        (directory / name).write_text("name: x\nbody: []\n", encoding="utf-8")
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)

    failures = check_repo.check_issue_templates()
    assert any("must disable blank issues" in failure for failure in failures)
    assert any("must ask for control_mode" in failure for failure in failures)
    assert any("must ask for registers" in failure for failure in failures)


def test_the_repository_gate_rejects_a_non_form_template(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import check_repo

    directory = tmp_path / ".github" / "ISSUE_TEMPLATE"
    directory.mkdir(parents=True)
    (directory / "config.yml").write_text(
        "blank_issues_enabled: false\n", encoding="utf-8"
    )
    for name in check_repo.ISSUE_FORMS:
        (directory / name).write_text("free text\n", encoding="utf-8")
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)

    failures = check_repo.check_issue_templates()
    assert len(failures) == len(check_repo.ISSUE_FORMS)
    assert all("is not an issue form" in failure for failure in failures)


def test_release_jobs_match_the_ci_workflow() -> None:
    import check_repo

    assert check_repo.check_release_jobs() == []


def test_a_renamed_ci_job_blocks_release(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import check_repo

    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "release.yml").write_bytes(
        (check_repo.ROOT / ".github/workflows/release.yml").read_bytes()
    )
    (workflows / "validate.yml").write_text(
        "jobs:\n"
        "  hacs:\n    runs-on: ubuntu-24.04\n"
        "  hassfest:\n    runs-on: ubuntu-24.04\n"
        "  validate:\n    runs-on: ubuntu-24.04\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)

    failures = check_repo.check_release_jobs()
    assert any("no job 'dependabot'" in failure for failure in failures)
    assert any("no job 'validate (min-ha)'" in failure for failure in failures)


def test_the_settings_script_sends_nothing_without_apply(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import apply_repo_settings

    exit_code = apply_repo_settings.main([])
    output = capsys.readouterr().out
    assert exit_code == 0
    assert "would apply: Branch protection for main" in output
    assert "Nothing was sent" in output


@pytest.mark.parametrize("suffix", [".txt", ".html", ".css", ".js"])
def test_the_legal_gate_rejects_a_copy_of_the_vendor_specification(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, suffix: str
) -> None:
    """A text extraction of the manufacturer's PDF is still the PDF."""

    import check_legal_audit

    extraction = (
        "AMTRON 4You 300\n"
        "Modbus RTU Specification\n"
        "Doc. Revision:  2.5\n"
        "Modbus-Version:  v 01.03\n"
        "Release information\n"
        "The following functional codes can be used\n"
    )
    (tmp_path / f"notes{suffix}").write_text(extraction, encoding="utf-8")
    (tmp_path / "citation.md").write_text(
        'See MENNEKES, "Modbus RTU Specification", revision 2.5.\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(check_legal_audit, "ROOT", tmp_path)

    failures = check_legal_audit._check_vendor_documents(
        [Path(f"notes{suffix}"), Path("citation.md")]
    )
    assert len(failures) == 1
    assert f"notes{suffix}" in failures[0]


def test_the_legal_gate_allows_a_citation_of_the_specification() -> None:
    import check_legal_audit

    assert check_legal_audit._check_vendor_documents(
        [Path("custom_components/mennekes_amtron_rtu/device/registers.py"), Path("docs/legal.md")]
    ) == []


def test_the_legal_gate_checks_git_quoted_names_and_missing_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Git path quoting must not hide payloads or vendor text from the audit."""

    import check_legal_audit

    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q", str(tmp_path)], check=True)
    paths = [Path("vendor/café.pdf"), Path("notes/café.txt"), Path("line\nbreak.txt")]
    for path in paths:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("Doc. Revision\nModbus-Version:\n", encoding="utf-8")
    subprocess.run([git, "add", "--", *map(str, paths)], cwd=tmp_path, check=True)
    monkeypatch.setattr(check_legal_audit, "ROOT", tmp_path)

    tracked = check_legal_audit.tracked_files(tmp_path)
    assert tracked is not None
    assert set(tracked) == set(paths)
    payload_failures = check_legal_audit._check_tracked_payloads(tracked)
    assert len(payload_failures) == 2  # forbidden directory and .pdf
    vendor_failures = check_legal_audit._check_vendor_documents(tracked)
    assert len(vendor_failures) == 2  # both names still lead to scanned text

    (tmp_path / paths[1]).unlink()
    failures = check_legal_audit._check_vendor_documents(tracked)
    assert any("unable to inspect tracked text file" in failure for failure in failures)


def test_the_repository_gate_keeps_catalog_names_consistent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The manifest name is what Home Assistant shows in the install list."""

    import check_repo

    assert check_repo.check_hacs_metadata() == []

    component = tmp_path / "custom_components" / "mennekes_amtron_rtu"
    component.mkdir(parents=True)
    (component / "manifest.json").write_text(
        json.dumps({"name": "Mennekes Amtron RTU"}), encoding="utf-8"
    )
    (tmp_path / "hacs.json").write_text(
        json.dumps(
            {
                "name": "MENNEKES AMTRON (Unofficial)",
                "homeassistant": check_repo.VERSION_CONFIG["min_homeassistant"],
                "filename": "ha-mennekes-amtron.zip",
                "zip_release": True,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    monkeypatch.setattr(check_repo, "COMPONENT", component)

    failures = check_repo.check_hacs_metadata()
    assert any("disagree" in failure for failure in failures)


def test_the_register_gate_rejects_an_icon_that_hides_a_device_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A device class carries its own, often state-dependent, icon."""

    import check_register_map

    assert check_register_map.check_entity_icons() == []

    icons = json.loads(
        (check_register_map.COMPONENT / "icons.json").read_text(encoding="utf-8")
    )
    icons["entity"]["sensor"]["temperature"] = {"default": "mdi:thermometer"}
    icons["entity"]["sensor"].pop("authorization_status")
    path = check_register_map.COMPONENT / "icons.json"
    original = path.read_text(encoding="utf-8")
    try:
        path.write_text(json.dumps(icons), encoding="utf-8")
        failures = check_register_map.check_entity_icons()
    finally:
        path.write_text(original, encoding="utf-8")

    assert any("temperature declares an icon" in failure for failure in failures)
    assert any("authorization_status has no icon" in failure for failure in failures)


def test_numeric_sensors_declare_a_display_precision() -> None:
    """Otherwise a float32 register shows as 230.10000610351562."""

    from custom_components.mennekes_amtron_rtu.sensor import SENSORS

    missing = [
        description.key
        for description in SENSORS
        if description.native_unit_of_measurement
        and description.suggested_display_precision is None
    ]
    assert missing == []


def test_the_hardware_document_keeps_its_sources_marked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """It mixes the Modbus specification with the installation manual."""

    import check_repo

    assert check_repo.check_hardware_document() == []

    docs = tmp_path / "docs" / "guide"
    docs.mkdir(parents=True)
    (docs / "hardware.md").write_text("Just connect the wires.\n", encoding="utf-8")
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)

    failures = check_repo.check_hardware_document()
    assert any("(Spec)" in failure for failure in failures)
    assert any("(Manual)" in failure for failure in failures)
    assert any("electrician" in failure for failure in failures)
    assert any("XG1" in failure for failure in failures)
    assert any("exactly one master" in failure for failure in failures)


def test_the_schema_gate_rejects_a_voluptuous_import(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Home Assistant aliases the old name, so only a gate catches a relapse."""

    import check_repo


    (tmp_path / "flow.py").write_text(
        "import voluptuous as vol\n\nSCHEMA = vol.Schema({})\n", encoding="utf-8"
    )
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)

    failures = check_repo.check_schema_library([tmp_path / "flow.py"])
    assert len(failures) == 1
    assert "flow.py:1 imports voluptuous" in failures[0]


def test_the_schema_gate_allows_naming_voluptuous_in_prose() -> None:
    """The comments explaining the migration must not trip the gate."""

    import check_repo

    assert check_repo.VOLUPTUOUS_IMPORT.match("# voluptuous was replaced") is None
    assert check_repo.VOLUPTUOUS_IMPORT.match("import voluptuous_serialize") is None
    assert check_repo.VOLUPTUOUS_IMPORT.match("import voluptuous as vol") is not None
    assert check_repo.VOLUPTUOUS_IMPORT.match("from voluptuous import Schema")


# --- the register fixture gate ----------------------------------------------


def test_register_fixture_matches_device_contract() -> None:
    import check_register_map

    assert check_register_map.check_register_fixture() == []


@pytest.mark.parametrize("group", ["registers", "blocks", "enums"])
@pytest.mark.parametrize("change", ["changed", "missing", "extra"])
def test_register_fixture_rejects_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, group: str, change: str,
) -> None:
    import check_register_map

    fixture = json.loads(check_register_map.REGISTER_REFERENCE.read_text())
    entries = fixture[group]
    key = next(iter(entries))
    if change == "missing":
        del entries[key]
    elif change == "extra":
        key = "extra"
        entries[key] = [1]
    else:
        entries[key][0] = -1
    path = tmp_path / "registers.json"
    path.write_text(json.dumps(fixture))
    monkeypatch.setattr(check_register_map, "REGISTER_REFERENCE", path)
    assert any(f"{group}.{key}:" in error for error in check_register_map.check_register_fixture())


def test_compile_check_uses_tracked_sources_without_writing_caches(tmp_path, monkeypatch):
    import check_repo

    path = tmp_path / "source.py"
    path.write_text("import sys")
    (tmp_path / "untracked.py").write_text("if")
    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    assert check_repo.check_python_compile([Path("source.py")]) == []
    assert not (tmp_path / "__pycache__").exists()
    path.write_text("if")
    assert "source.py" in check_repo.check_python_compile([Path("source.py")])[0]


# --- the validation locks stay direct-only ---------------------------------


def test_the_lock_gate_passes_on_this_repository() -> None:
    import check_repo

    assert check_repo.check_direct_dependency_locks() == []


@pytest.mark.parametrize(
    ("lock", "replacement"),
    [
        ("requirements-dev.txt", "# pymodbus[serial]==3.13.1"),
        ("requirements-dev.txt", "pymodbus[serial]>=3.13.1"),
        ("requirements-dev.txt", "pymodbus==3.13.*"),
        ("requirements-dev.txt", "pymodbus==3.13.1\npymodbus==3.13.2"),
        ("requirements-dev.txt", "pymodbus==3.13.1; python_version < '3.10'"),
        ("requirements-dev.txt", "pymodbus=="),
        ("requirements-dev-min-ha.txt", "pymodbus[serial]==3.13.10"),
        ("requirements-dev-min-ha.txt", "pymodbus==3.13.1"),
    ],
)
def test_lock_requires_a_real_pymodbus_pin(
    validation_locks: Path, lock: str, replacement: str
) -> None:
    import check_repo

    (validation_locks / lock).write_text(f"pytest==9.2.0\n{replacement}\n", encoding="utf-8")
    assert any(lock in error for error in check_repo.check_direct_dependency_locks())


@pytest.fixture
def validation_locks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    import check_repo

    monkeypatch.setattr(check_repo, "ROOT", tmp_path)
    monkeypatch.setitem(check_repo.VERSION_CONFIG, "pymodbus_minimum", "3.13.1")
    for name in check_repo.REQUIREMENTS_LOCKS:
        (tmp_path / name).write_text("pymodbus[serial]==3.13.1\n", encoding="utf-8")
    return tmp_path


def test_the_lock_gate_rejects_a_transitive_pin(validation_locks: Path) -> None:
    import check_repo

    (validation_locks / "requirements-dev.txt").write_text(
        "pymodbus==3.13.1\nmypy-extensions==1.1.0\ntyping-extensions==4.16.0\n",
        encoding="utf-8",
    )
    failures = check_repo.check_direct_dependency_locks()
    assert len(failures) == 1
    assert "mypy-extensions" in failures[0]
    assert "typing-extensions" in failures[0]
    assert "requirements-dev.txt" in failures[0]


def test_the_lock_gate_allows_extras_and_comments(validation_locks: Path) -> None:
    import check_repo

    (validation_locks / "requirements-dev.txt").write_text(
        "pymodbus==3.13.1  # resolved without the extra\npytest==9.1.1\n",
        encoding="utf-8",
    )
    assert check_repo.check_direct_dependency_locks() == []


def test_the_lock_gate_rejects_reintroducing_a_pip_compile_source(validation_locks: Path) -> None:
    import check_repo

    (validation_locks / "requirements-dev.in").write_text("ruff==0.17.0\n", encoding="utf-8")
    failures = check_repo.check_direct_dependency_locks()
    assert len(failures) == 1
    assert "requirements-dev.in selects pip-compile" in failures[0]


def test_entity_reference_uses_public_names_instead_of_register_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import check_register_map

    assert check_register_map.check_entity_reference() == []
    reference = tmp_path / "entities.md"
    reference.write_text(
        check_register_map.ENTITY_REFERENCE.read_text(encoding="utf-8").replace(
            "`sensor.*_total_energy`", "`sensor.*_energy_total`"
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(check_register_map, "ENTITY_REFERENCE", reference)
    failures = check_register_map.check_entity_reference()
    assert len(failures) == 1
    assert "sensor.energy_total" in failures[0]
