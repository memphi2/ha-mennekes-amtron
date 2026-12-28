"""Publication must preserve immutable versions and keep unavailable apps hidden."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tomllib
from copy import deepcopy
from functools import partial

import pytest
import yaml

from scripts import build_service_app as app_export
from scripts import publish_service_catalog as catalog
from scripts import service_image as images
from scripts import service_inputs as inputs
from scripts.build_service_app import export

INFO = {
    "repository": "memphi2/ha-mennekes-amtron",
    "version": "1.2.0",
    "commit": "a" * 40,
    # The integration's source release deliberately differs from the app version.
    "source_tag": "v1.3.0",
    "channel": "apps",
}
INITIAL = {**INFO, "version": "1.1.0", "source_tag": "v1.1.0"}
DIGEST = "sha256:" + "b" * 64
OTHER_DIGEST = "sha256:" + "c" * 64


def catalog_tree(files):
    return {
        "truncated": False,
        "tree": [
            {"path": path, "mode": "100644", "type": "blob",
             "sha": hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data, usedforsecurity=False).hexdigest()}
            for path, data in files.items()
        ],
    }


@pytest.mark.parametrize("profile", [None, "amtron-test-123"])
def test_api_smoke_uses_init_and_exact_profile_only_when_requested(monkeypatch, profile):
    commands = []

    def stop_before_container_start(*command):
        commands.append(command)
        raise RuntimeError("startup intercepted")

    monkeypatch.setattr(images, "run", stop_before_container_start)
    with pytest.raises(RuntimeError, match="startup intercepted"):
        images.smoke("amtron-service:test", apparmor_profile=profile)
    assert len(commands) == 1
    command = commands[0]
    assert command[:3] == ("docker", "run", "--detach")
    assert ("--init" in command) is (profile is not None)
    assert [arg for arg in command if arg.startswith("--security-opt=apparmor=")] == (
        [] if profile is None else [f"--security-opt=apparmor={profile}"]
    )
    assert "--read-only" in command
    assert "--cap-drop=ALL" in command
    assert "--security-opt=no-new-privileges" in command


def test_api_smoke_as_root_requires_the_root_user_and_keeps_docker_defaults(monkeypatch):
    commands = []

    filled = []

    def run(*command):
        commands.append(command)
        if command[:3] == ("docker", "run", "--rm"):
            return b"10001\n" if command[3] == "plain" else b"0\n"
        if command[:2] == ("docker", "volume"):
            return b""
        raise RuntimeError("startup intercepted")

    def fill(command, **how):
        filled.append((command, json.loads(how["input"])))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(images, "run", run)
    monkeypatch.setattr(images.subprocess, "run", fill)
    with pytest.raises(ValueError, match="does not run as root"):
        images.smoke("plain", as_root=True)
    with pytest.raises(RuntimeError, match="startup intercepted"):
        images.smoke("amtron-app:test", as_root=True)
    [create] = [command for command in commands if command[:3] == ("docker", "volume", "create")]
    volume = create[3]
    # The options go into the root-owned volume as root, then the volume goes.
    [(fill_command, options)] = filled
    assert fill_command[fill_command.index("--user") + 1] == "0:0"
    assert f"{volume}:/data" in fill_command
    assert "os.chown('/data', 0, 0)" in fill_command[-1]
    assert options["read_only"] is True
    assert commands[-1] == ("docker", "volume", "rm", "--force", volume)
    command = commands[-2]
    assert f"{volume}:/data" in command
    assert "--user" not in command
    assert "--cap-drop=ALL" not in command
    assert "--read-only" in command
    assert "--security-opt=no-new-privileges" in command


@pytest.mark.parametrize("profile", ["", "unconfined", "name/other", "name\n", "name space", "-name", "a" * 129, True])
def test_api_smoke_rejects_invalid_or_unconfined_profile_before_docker(monkeypatch, profile):
    monkeypatch.setattr(images, "run", lambda *_args: pytest.fail("Docker must not run"))
    with pytest.raises(ValueError, match="AppArmor profile"):
        images.smoke("amtron-service:test", apparmor_profile=profile)


@pytest.mark.parametrize("info", [INFO, INITIAL], ids=["updated", "initial"])
def test_catalog_allowlists_only_distributable_files(info):
    files = catalog.catalog_files(info, DIGEST)
    channel = info["channel"]
    assert yaml.safe_load(files["repository.yaml"])["url"].endswith(f"#{channel}")
    assert "mennekes_amtron_modbus/config.yaml" in files
    assert "mennekes_amtron_modbus/DOCS.md" in files
    assert files["mennekes_amtron_modbus/apparmor.txt"] == (
        images.ROOT / "modbus_service/apparmor.txt"
    ).read_bytes()
    languages = {
        path.stem
        for path in (images.ROOT / "custom_components/mennekes_amtron_rtu/translations").glob("*.json")
    }
    assert {
        path.removeprefix("mennekes_amtron_modbus/translations/").removesuffix(".yaml")
        for path in files
        if path.startswith("mennekes_amtron_modbus/translations/")
    } == languages
    for language in languages:
        assert files[f"mennekes_amtron_modbus/translations/{language}.yaml"] == (
            images.ROOT / "modbus_service/translations" / f"{language}.yaml"
        ).read_bytes()
    assert {"LICENSE", "NOTICE", "release.json"} <= files.keys()
    assert not any(
        path.endswith((".pyc", ".zip")) or path.startswith(".github/") for path in files
    )
    assert json.loads(files["release.json"])["digest"] == DIGEST
    assert json.loads(files["release.json"])["catalog_channel"] == channel
    config = yaml.safe_load(files["mennekes_amtron_modbus/config.yaml"])
    assert "image" not in config  # Supervisor must select the build path.
    assert config["apparmor"] is True
    assert files["mennekes_amtron_modbus/Dockerfile"] == (
        (images.ROOT / "Dockerfile").read_bytes() + b"USER root\n"
    )
    assert b"ghcr.io" not in files["README.md"]
    assert f"/releases/tag/{info['source_tag']}".encode() in files["README.md"]
    assert "mennekes_amtron_modbus/custom_components/mennekes_amtron_rtu/device/server.py" in files
    assert "mennekes_amtron_modbus/modbus_service/THIRD_PARTY_NOTICES.txt" in files


@pytest.mark.parametrize("change", ["downgrade", "digest", "source", "channel"])
def test_catalog_never_regresses_or_replaces_a_release(change):
    old = {**INFO, "digest": DIGEST, "catalog_channel": "apps"}
    if change == "downgrade":
        old["version"] = "1.2.1"
    elif change == "digest":
        old["digest"] = OTHER_DIGEST
    elif change == "source":
        old["commit"] = "d" * 40
    else:
        old["channel"] = "other"
    with pytest.raises(ValueError, match=r"downgrade|differs|replacement"):
        catalog.check_forward(old, INFO, DIGEST)


def test_catalog_same_version_is_idempotent_and_newer_version_can_advance():
    current = {**INFO, "digest": DIGEST, "catalog_channel": "apps"}
    newer = {**INFO, "version": "1.2.1", "source_tag": "v1.3.1"}
    assert catalog.check_forward(current, INFO, DIGEST) is False
    assert catalog.check_forward(current, newer, OTHER_DIGEST) is True


@pytest.mark.parametrize("change", ["dockerfile", "missing_profile", "extra", "symlink", "executable", "duplicate", "submodule", "truncated"])
def test_catalog_tree_rejects_installation_drift_even_with_unchanged_metadata(monkeypatch, change):
    files = catalog.catalog_files(INFO, DIGEST)
    tree = catalog_tree(files)
    prefix = "mennekes_amtron_modbus/"
    item = next(item for item in tree["tree"] if item["path"] == prefix + "Dockerfile")
    if change == "dockerfile":
        item["sha"] = "0" * 40
    elif change == "missing_profile":
        tree["tree"] = [item for item in tree["tree"] if item["path"] != prefix + "apparmor.txt"]
    elif change == "extra":
        tree["tree"].append({**item, "path": prefix + "run.sh"})
    elif change in ("symlink", "executable"):
        item["mode"] = "120000" if change == "symlink" else "100755"
    elif change == "duplicate":
        tree["tree"].append(dict(item))
    elif change == "submodule":
        item.update(type="commit", mode="160000")
    else:
        tree["truncated"] = True
    monkeypatch.setattr(catalog, "api", lambda *_args: tree)
    with pytest.raises(ValueError, match="catalog"):
        catalog.verify_catalog_tree(INFO["repository"], "e" * 40, files)


def test_reused_catalog_is_checked_against_original_git_source_not_current_docs(tmp_path, monkeypatch):
    executable = shutil.which("git")
    assert executable is not None
    root = tmp_path / "source"
    root.mkdir()
    for path in ("modbus_service", "custom_components"):
        shutil.copytree(catalog.ROOT / path, root / path, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("Dockerfile", "pyproject.toml", "requirements-service.txt", "LICENSE", "NOTICE"):
        shutil.copy2(catalog.ROOT / name, root / name)
    def git(*args):
        return subprocess.check_output([executable, *args], cwd=root)

    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "source")
    commit = git("rev-parse", "HEAD").decode().strip()
    info = {**INFO, "commit": commit}
    monkeypatch.setattr(catalog, "ROOT", root)
    monkeypatch.setattr(catalog, "run", lambda _, *args: git(*args))
    expected = catalog.catalog_files(info, DIGEST)
    (root / "modbus_service/CHANGELOG.md").write_text("different")
    assert expected == catalog.catalog_files(info, DIGEST, source_ref=commit)
    requests = []

    def api(repository, endpoint):
        assert repository == INFO["repository"]
        requests.append(endpoint)
        if endpoint == "git/ref/heads/apps":
            return {"object": {"sha": "e" * 40}}
        assert endpoint == f"git/trees/{'e' * 40}?recursive=1"
        tree = catalog_tree(expected)
        tree["tree"].append({"path": "mennekes_amtron_modbus", "type": "tree", "mode": "040000"})
        return tree

    monkeypatch.setattr(catalog, "api", api)
    catalog.verify_existing_catalog(info, DIGEST)
    assert len(requests) == 2


@pytest.mark.parametrize("version", ["1.2.0b1", "1.2.0rc1"])
def test_prereleases_cannot_be_rendered_into_the_stable_catalog(version):
    with pytest.raises(ValueError, match="expected"):
        catalog.catalog_files({**INFO, "version": version}, DIGEST)


def stub_source(monkeypatch):
    # The Git tree reader has its own integration test above.
    source = app_export.app_files(images.ROOT)
    monkeypatch.setattr(catalog, "app_files", lambda *_: source)
    monkeypatch.setattr(catalog, "run", lambda *_: b"icon")
    monkeypatch.setattr(catalog, "fingerprint", lambda _: DIGEST[7:])


def catalog_repository(monkeypatch, initial):
    """Simulate the Git API, including immutable commits and failed ref updates."""
    stub_source(monkeypatch)
    references, commits, trees = {}, {}, {}
    committed_files, tree_files = {}, {}
    events, published, fail_once = [], [], set()
    serial = 0

    def new_sha():
        nonlocal serial
        serial += 1
        return f"{serial:040x}"

    for branch, metadata in initial.items():
        sha = new_sha()
        references[branch] = sha
        commits[sha] = deepcopy(metadata)
        source = {key: metadata[key] for key in INFO}
        committed_files[sha] = catalog_tree(catalog.catalog_files(source, metadata["digest"]))

    def api(_repository, endpoint, payload=None, **_kwargs):
        events.append((endpoint, payload))
        if endpoint.startswith("git/ref/heads/"):
            sha = references.get(endpoint.removeprefix("git/ref/heads/"))
            return {"object": {"sha": sha}} if sha is not None else None
        if endpoint.startswith("contents/release.json?ref="):
            metadata = commits[endpoint.split("=", 1)[1]]
            return {"content": base64.b64encode(json.dumps(metadata).encode()).decode()}
        if endpoint.startswith("git/trees/"):
            return committed_files[endpoint.split("/", 2)[2].split("?", 1)[0]]
        if endpoint == "git/trees":
            sha = new_sha()
            trees[sha] = json.loads(next(
                item["content"] for item in payload["tree"] if item["path"] == "release.json"
            ))
            entries = []
            for item in payload["tree"]:
                if "content" in item:
                    entries.extend(catalog_tree({item["path"]: item["content"].encode()})["tree"])
                else:
                    entries.append(dict(item))
            tree_files[sha] = {"truncated": False, "tree": entries}
            return {"sha": sha}
        if endpoint == "git/commits":
            sha = new_sha()
            commits[sha] = trees[payload["tree"]]
            committed_files[sha] = tree_files[payload["tree"]]
            return {"sha": sha}
        if endpoint == "git/refs":
            branch = payload["ref"].removeprefix("refs/heads/")
            assert branch not in references
            references[branch] = payload["sha"]
            published.append(branch)
            return {"object": {"sha": payload["sha"]}}
        assert endpoint == "git/blobs"
        data = base64.b64decode(payload["content"])
        return {"sha": catalog_tree({"image": data})["tree"][0]["sha"]}

    def patch(command, **kwargs):
        assert command[3] == "PATCH"
        branch = command[4].rsplit("/", 1)[1]
        payload = json.loads(kwargs["input"])
        assert payload["force"] is False
        if branch in fail_once:
            fail_once.remove(branch)
            return subprocess.CompletedProcess(command, 1, b"", b"interrupted")
        references[branch] = payload["sha"]
        published.append(branch)
        return subprocess.CompletedProcess(command, 0, b"{}", b"")

    monkeypatch.setattr(catalog, "remote_commit", lambda *_: INFO["commit"])
    def verified_source(_commit):
        events.append(("verified", None))
        return DIGEST[7:]

    monkeypatch.setattr(catalog, "fingerprint", verified_source)
    monkeypatch.setattr(catalog, "api", api)
    monkeypatch.setattr(catalog.subprocess, "run", patch)
    return references, commits, events, published, fail_once


def test_publication_creates_only_the_apps_catalog(monkeypatch):
    refs, commits, events, published, _fail = catalog_repository(monkeypatch, {})
    catalog.publish(INITIAL, DIGEST)
    assert published == ["apps"]
    assert commits[refs["apps"]] == {**INITIAL, "digest": DIGEST, "catalog_channel": "apps"}
    assert events[:2] == [("verified", None), ("git/ref/heads/apps", None)]


def test_interrupted_update_can_retry_without_republishing(monkeypatch):
    initial = {"apps": {**INITIAL, "catalog_channel": "apps", "digest": OTHER_DIGEST}}
    refs, commits, _events, published, fail = catalog_repository(monkeypatch, initial)
    fail.add("apps")
    with pytest.raises(ValueError, match="concurrently"):
        catalog.publish(INFO, DIGEST)
    assert not published
    catalog.publish(INFO, DIGEST)
    completed = refs["apps"]
    assert commits[completed] == {**INFO, "digest": DIGEST, "catalog_channel": "apps"}
    catalog.publish(INFO, DIGEST)
    assert refs["apps"] == completed
    assert published == ["apps"]


def test_same_version_catalog_retry_refuses_changed_installation_files(monkeypatch):
    metadata = {**INFO, "digest": DIGEST, "catalog_channel": "apps"}
    refs, _commits, _events, published, _fail = catalog_repository(monkeypatch, {"apps": metadata})
    before = dict(refs)
    original_api = catalog.api

    def corrupted_api(repository, endpoint, *args, **kwargs):
        result = original_api(repository, endpoint, *args, **kwargs)
        if endpoint.startswith("git/trees/"):
            result = deepcopy(result)
            next(item for item in result["tree"] if item["path"].endswith("/Dockerfile"))["sha"] = "0" * 40
        return result

    monkeypatch.setattr(catalog, "api", corrupted_api)
    with pytest.raises(ValueError, match="files differ"):
        catalog.publish(INFO, DIGEST)
    assert refs == before
    assert not published


@pytest.mark.parametrize("failure", ["downgrade", "source", "channel"])
def test_invalid_catalog_preflight_prevents_every_target_mutation(monkeypatch, failure):
    info = INFO
    if failure == "downgrade":
        initial = {"apps": {**info, "catalog_channel": "apps", "version": "1.2.1", "digest": OTHER_DIGEST}}
    else:
        entry = {**info, "digest": DIGEST, "catalog_channel": "apps"}
        if failure == "source":
            entry["commit"] = "d" * 40
        else:
            entry["catalog_channel"] = "different"
        initial = {"apps": entry}
    refs, _commits, events, published, _fail = catalog_repository(monkeypatch, initial)
    old_refs = dict(refs)
    with pytest.raises(ValueError, match=r"downgrade|differs"):
        catalog.publish(info, DIGEST)
    assert not published
    assert refs == old_refs
    assert all(payload is None for _, payload in events)


def test_changed_source_prevents_all_catalog_mutations(monkeypatch):
    monkeypatch.setattr(catalog, "remote_commit", lambda *_: INFO["commit"])
    monkeypatch.setattr(catalog, "fingerprint", lambda _: OTHER_DIGEST[7:])
    monkeypatch.setattr(catalog, "api", lambda *_: pytest.fail("unexpected catalog access"))
    with pytest.raises(ValueError, match="source differs"):
        catalog.publish(INFO, DIGEST)


def test_catalog_updates_use_fast_forward_only(monkeypatch):
    monkeypatch.setattr(catalog, "remote_commit", lambda *_: INFO["commit"])
    stub_source(monkeypatch)
    previous = {**INFO, "version": "1.1.1", "digest": OTHER_DIGEST, "catalog_channel": "apps"}

    def api(_repository, endpoint, payload=None, **_kwargs):
        if endpoint.startswith("git/ref/"):
            return {"object": {"sha": "e" * 40}}
        if endpoint.startswith("contents/"):
            return {"content": base64.b64encode(json.dumps(previous).encode()).decode()}
        return {"sha": "f" * 40}

    monkeypatch.setattr(catalog, "api", api)

    def run(*_args, **kwargs):
        assert json.loads(kwargs["input"])["force"] is False
        return subprocess.CompletedProcess([], 1, b"", b"not fast forward")

    monkeypatch.setattr(catalog.subprocess, "run", run)
    with pytest.raises(ValueError, match="concurrently"):
        catalog.publish(INFO, DIGEST)


def test_local_export_builds_the_checkout_instead_of_pulling_a_published_image(
    tmp_path,
):
    output = tmp_path / "app"
    export(output)
    assert "image" not in yaml.safe_load((output / "config.yaml").read_text())
    # The image runs as its own user; only the Supervisor app is root again.
    assert "\nUSER 10001\n" in (images.ROOT / "Dockerfile").read_text()
    assert (output / "Dockerfile").read_text() == (images.ROOT / "Dockerfile").read_text() + "USER root\n"
    assert (output / "apparmor.txt").read_bytes() == (
        images.ROOT / "modbus_service/apparmor.txt"
    ).read_bytes()
    device = "custom_components/mennekes_amtron_rtu/device"
    from custom_components.mennekes_amtron_rtu.device.console_http import APP_ASSETS

    assets = {filename for filename, _mime in APP_ASSETS.values()}
    for asset in assets:
        assert (output / device / asset).read_bytes() == (images.ROOT / device / asset).read_bytes()
    assert not (output / device / "__pycache__").exists()
    with pytest.raises(FileExistsError):
        export(output)


def test_docker_context_only_admits_package_patterns_under_custom_components():
    root = images.ROOT
    packaging = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["setuptools"]
    device = packaging["package-dir"]["amtron_device"]
    patterns = ("*.py", *packaging["package-data"]["amtron_device"])
    rules = (root / ".dockerignore").read_text().splitlines()
    assert rules[0] == "**"
    assert {rule for rule in rules if rule.startswith("!custom_components")} == {
        f"!{device}/{pattern}" for pattern in patterns
    }


@pytest.fixture
def app_source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    for name in ("Dockerfile", "pyproject.toml", "requirements-service.txt", "LICENSE", "NOTICE"):
        shutil.copy2(images.ROOT / name, source / name)
    shutil.copytree(images.ROOT / "modbus_service", source / "modbus_service")
    return source


def test_app_export_from_commit_reads_all_assets_in_two_batches(app_source, monkeypatch):
    device = app_source / "custom_components/mennekes_amtron_rtu/device"
    device.mkdir(parents=True)
    for index in range(10):
        (device / f"part{index}.py").write_text(f"VALUE = {index}")
    (device / "app_odd\nname.js").write_bytes(b"\x00\xff")
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q"], cwd=app_source, check=True)
    subprocess.run([git, "add", "."], cwd=app_source, check=True)
    subprocess.run([git, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "-qm", "source"], cwd=app_source, check=True)
    expected = app_export.app_files(app_source)
    (device / "part1.py").unlink()
    calls = []
    run = subprocess.run

    def trace(cmd, **kwargs):
        calls.append(cmd[1:])
        return run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", trace)
    assert app_export.app_files(app_source, "HEAD") == expected
    assert calls.count(["cat-file", "--batch"]) == 2
    assert len(calls) == 4


def test_local_export_ignores_untracked_files_but_includes_working_edits(
    tmp_path, monkeypatch, app_source
):
    source = app_source
    device = "custom_components/mennekes_amtron_rtu/device"
    (source / device).mkdir(parents=True)
    driver = source / device / "service.py"
    driver.write_text("original")
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q"], cwd=source, check=True)
    subprocess.run([git, "add", "."], cwd=source, check=True)
    driver.write_text("edited")
    (source / device / "local.py").touch()
    (source / device / "app_test.js").touch()
    (source / "modbus_service/translations/local.yaml").touch()
    monkeypatch.setattr(app_export, "ROOT", source)
    output = tmp_path / "export"
    export(output)
    assert list((output / device).iterdir()) == [output / device / "service.py"]
    assert (output / device / "service.py").read_text() == "edited"
    assert not (output / "translations/local.yaml").exists()
    assert (output / "translations/en.yaml").is_file()


@pytest.mark.parametrize("distribution", ["catalog", "local"])
def test_app_exports_fail_instead_of_silently_omitting_the_security_profile(
    tmp_path, monkeypatch, distribution, app_source
):
    source = app_source
    profile = source / "modbus_service/apparmor.txt"
    profile.unlink()
    if distribution == "catalog":
        monkeypatch.setattr(catalog, "ROOT", source)
        generate = partial(catalog.catalog_files, INFO, DIGEST)
    else:
        monkeypatch.setattr(app_export, "ROOT", source)
        generate = partial(app_export.export, tmp_path / "exported")
    with pytest.raises(FileNotFoundError) as error:
        generate()
    assert error.value.filename == str(profile)


def test_app_translations_cover_every_configuration_option():
    app = images.ROOT / "modbus_service"
    config = yaml.safe_load((app / "config.yaml").read_text())
    for path in (app / "translations").glob("*.yaml"):
        translated = yaml.safe_load(path.read_text())
        assert set(translated["configuration"]) == set(config["schema"])


def test_release_pipeline_orders_source_release_and_catalog_publication():
    workflow = yaml.safe_load(
        (images.ROOT / ".github/workflows/release.yml").read_text()
    )
    jobs = workflow["jobs"]
    assert set(jobs) == {"main-validation", "service-plan", "publish", "service-catalog"}
    for job in ("service-plan", "service-catalog", "publish"):
        commands = "\n".join(step.get("run", "") for step in jobs[job]["steps"])
        assert "requirements-release.txt" in commands
        assert "requirements-dev.txt" not in commands
    assert set(jobs["service-plan"]["needs"]) == {"main-validation"}
    assert set(jobs["publish"]["needs"]) == {"main-validation", "service-plan"}
    assert set(jobs["service-catalog"]["needs"]) == {"publish", "main-validation", "service-plan"}
    assert "catalog_required" in jobs["service-catalog"]["if"]
    assert all("packages" not in job.get("permissions", {}) for job in jobs.values())
    assert jobs["service-catalog"]["concurrency"]["cancel-in-progress"] is False
    assert jobs["service-catalog"]["concurrency"]["group"] == "service-catalog"


def test_main_push_and_pull_request_require_native_profile_validation_and_codeql():
    workflows = images.ROOT / ".github/workflows"
    validate = yaml.safe_load((workflows / "validate.yml").read_text())
    codeql = yaml.safe_load((workflows / "codeql.yml").read_text())
    for workflow in (validate, codeql):
        # PyYAML's YAML 1.1 loader reads the GitHub Actions 'on' key as True.
        triggers = workflow.get("on", workflow.get(True))
        assert set(triggers["push"]["branches"]) == {"main"}
        assert "pull_request" in triggers
    job = validate["jobs"]["modbus-service"]
    assert "github.event_name != 'schedule'" in job["if"]
    assert "needs.ha-release.outputs.changed" in job["if"]
    assert not job.get("continue-on-error")
    assert {item["architecture"] for item in job["strategy"]["matrix"]["include"]} == {"amd64", "aarch64"}
    steps = job["steps"]
    builds = [
        (step, shlex.split(line))
        for step in steps for line in step.get("run", "").splitlines()
        if line.strip().startswith("docker build ")
    ]
    assert len(builds) == 2
    assert builds[1][1][-1].endswith("/amtron-app")
    build_step, build_command = builds[0]
    # Asset filtering must be exercised before merge, with the very same
    # repository-root .dockerignore that the release build uses.
    assert build_command[-1] == "."
    assert "working-directory" not in build_step
    assert "service_image.py --image amtron-service:test" in build_step["run"]
    checks = [step for step in steps if "check_service_apparmor.py" in step.get("run", "")]
    assert len(checks) == 1
    check = checks[0]
    assert check["run"] == "python scripts/check_service_apparmor.py --image amtron-service:test"
    assert "if" not in check
    assert not check.get("continue-on-error")
    assert "apt-get install --yes --no-install-recommends apparmor" in steps[steps.index(check) - 1]["run"]
    release = yaml.safe_load((workflows / "release.yml").read_text())
    assert "service-images" not in release["jobs"]


@pytest.mark.parametrize("expected", ["matching", "changed", "missing", "invalid"])
def test_release_planner_checks_trusted_main_before_running_repository_code(tmp_path, expected):
    workflow = yaml.safe_load((images.ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["service-plan"]["steps"]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0]["with"]["ref"] == "refs/heads/main"
    assert steps[0]["with"]["persist-credentials"] is False
    guard = steps[1]
    assert guard["env"] == {"VALIDATED_COMMIT": "${{ needs.main-validation.outputs.commit }}"}
    assert "run" in guard
    assert steps[2]["uses"].startswith("actions/setup-python@")
    git_path = shutil.which("git")
    bash_path = shutil.which("bash")
    assert git_path
    assert bash_path

    def git(*args):
        return subprocess.run(
            [git_path, "-c", "commit.gpgsign=false", *args],
            cwd=tmp_path, check=True, capture_output=True, text=True,
        ).stdout.strip()

    git("init", "--quiet")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--quiet", "--allow-empty", "-m", "validated")
    validated = git("rev-parse", "HEAD")
    if expected == "changed":
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--quiet", "--allow-empty", "-m", "advanced")
    env = dict(os.environ)
    env.pop("VALIDATED_COMMIT", None)
    if expected != "missing":
        env["VALIDATED_COMMIT"] = "$(touch injected)" if expected == "invalid" else validated
    result = subprocess.run(
        [bash_path, "-c", guard["run"]], cwd=tmp_path, env=env,
        capture_output=True, text=True, check=False,
    )
    assert (result.returncode == 0) is (expected == "matching")
    assert not (tmp_path / "injected").exists()


def test_app_metadata_and_source_release_versions_are_independent(tmp_path, monkeypatch):
    monkeypatch.setattr(inputs, "ROOT", tmp_path)
    app = tmp_path / "modbus_service"
    app.mkdir()
    (app / "config.yaml").write_text(yaml.safe_dump({"arch": ["amd64", "aarch64"]}))
    monkeypatch.setattr(inputs, "read_integration_version", lambda: "1.2.0")
    monkeypatch.setattr(inputs, "read_service_version", lambda root: "1.1.0" if root == tmp_path else None)
    monkeypatch.setattr(inputs, "git", lambda *_: INFO["commit"].encode())
    info = inputs.release_info(INFO["repository"], "v1.2.0")
    assert info["version"] == "1.1.0"
    assert info["source_tag"] == "v1.2.0"
    assert info["channel"] == "apps"
    with pytest.raises(ValueError, match="tag differs"):
        inputs.release_info(INFO["repository"], "v1.1.0")


@pytest.mark.parametrize("case", ["valid", "missing", "skipped", "wrong_sha", "failed_retry"])
def test_tag_reuse_requires_each_successful_main_job(case):
    workflow = yaml.safe_load((images.ROOT / ".github/workflows/release.yml").read_text())
    gate = next(step["run"] for step in workflow["jobs"]["main-validation"]["steps"] if step.get("id") == "source")
    expression = gate.split("jq -se --argjson required", 1)[1].split("'", 2)[1]
    required = json.loads(re.search(r"required='(\[.*?\])'", gate)[1])
    jobs = [
        {"name": name, "id": i, "head_sha": "abc", "run_attempt": 1,
         "status": "completed", "conclusion": "success"}
        for i, name in enumerate(required)
    ]
    if case == "missing":
        jobs.pop()
    elif case == "skipped":
        jobs[0]["conclusion"] = "skipped"
    elif case == "wrong_sha":
        jobs[0]["head_sha"] = "def"
    elif case == "failed_retry":
        jobs.append({**jobs[0], "run_attempt": 2, "conclusion": "failure"})
    jq = shutil.which("jq")
    assert jq is not None
    result = subprocess.run(
        [jq, "-se", "--argjson", "required", json.dumps(required), "--arg", "sha", "abc", expression],
        input=json.dumps({"jobs": jobs}), text=True, capture_output=True, check=False,
    )
    assert (result.returncode == 0) == (case == "valid")


@pytest.mark.parametrize(("name", "expired", "reusable"), [
    ("latest-ha-2026.11.2-attempt-2", False, True),
    ("latest-ha-2026.11.2-attempt-1", True, False),
    ("latest-ha-2026.11.20-attempt-1", False, False),
    ("latest-ha-2026.10.4-attempt-1", False, False),
])
def test_release_reuses_only_the_current_stable_version(name, expired, reusable):
    jobs = yaml.safe_load((images.ROOT / ".github/workflows/release.yml").read_text())["jobs"]
    steps = jobs["main-validation"]["steps"]
    comparison = next(step["run"] for step in steps if step.get("id") == "freshness")
    expression = comparison.split("jq -s --arg prefix", 1)[1].split("'", 2)[1]
    jq = shutil.which("jq")
    assert jq is not None
    result = subprocess.run(
        [jq, "-s", "--arg", "prefix", "latest-ha-2026.11.2-attempt-", expression],
        input=json.dumps({"artifacts": [{"name": name, "expired": expired}]}),
        text=True, capture_output=True, check=True,
    )
    assert json.loads(result.stdout) is reusable
    assert steps[-1]["if"] == "steps.freshness.outputs.reusable == 'false'"
    assert "check_validate.py" in steps[-1]["run"]
