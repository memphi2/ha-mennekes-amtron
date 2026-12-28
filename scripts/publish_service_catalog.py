"""Advance a generated app catalog only after verifying the source release."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
from typing import Any

import yaml
from build_service_app import app_files
from packaging.version import Version
from release_check import remote_commit, run
from release_version import (
    CATALOG_BRANCH,
    DEFAULT_REPOSITORY,
    validate_tag,
    validate_version,
)
from service_inputs import ROOT, fingerprint, release_info

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SHA = re.compile(r"[0-9a-f]{40}")


def validate_catalog(value: dict[str, Any], repository: str) -> dict[str, str]:
    """Validate the source identity of a published app catalog."""
    required = {"version", "commit", "channel", "repository", "digest", "source_tag", "catalog_channel"}
    if value.keys() != required:
        raise ValueError("invalid app catalog metadata fields")
    if not all(isinstance(item, str) for item in value.values()):
        raise ValueError("invalid app catalog metadata values")
    validate_version(value["version"])
    validate_tag(value["source_tag"])
    if (
        value["repository"] != repository
        or value["channel"] != CATALOG_BRANCH
        or value["catalog_channel"] != CATALOG_BRANCH
        or not SHA.fullmatch(value["commit"])
        or not DIGEST.fullmatch(value["digest"])
    ):
        raise ValueError("app catalog identity differs")
    return value


def api(
    repository: str,
    endpoint: str,
    payload: dict[str, Any] | None = None,
    *,
    missing_ok: bool = False,
) -> dict[str, Any] | None:
    command = ["gh", "api", f"repos/{repository}/{endpoint}"]
    if payload is not None:
        command.extend(("--method", "POST", "--input", "-"))
    result = subprocess.run(
        command,
        input=json.dumps(payload).encode() if payload is not None else None,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        if missing_ok and "(HTTP 404)" in result.stderr.decode():
            return None
        raise ValueError("catalog API request failed; check repository access")
    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        raise ValueError("invalid catalog API response")
    return data


def _release_metadata(info: dict[str, str], digest: str) -> dict[str, str]:
    """Apply the same identity checks to new and existing catalog entries."""
    metadata = {**info, "digest": digest, "catalog_channel": CATALOG_BRANCH}
    return validate_catalog(metadata, info["repository"])


def catalog_files(
    info: dict[str, str], digest: str, *, source_ref: str | None = None,
) -> dict[str, bytes]:
    """Publish the tested Supervisor build context from the approved source."""
    metadata = _release_metadata(info, digest)
    prefix = "mennekes_amtron_modbus/"
    source = app_files(ROOT, source_ref)
    if "image" in yaml.safe_load(source["config.yaml"]):
        raise ValueError("app must build from source")
    # App docs link to the reviewed release even after main advances.
    for name in ("README.md", "DOCS.md"):
        source[name] = source[name].replace(
            b"/blob/main/docs/", f"/blob/{info['source_tag']}/docs/".encode()
        )
    files = {prefix + name: content for name, content in source.items()}
    for name in ("LICENSE", "NOTICE"):
        files[name] = source[name]
    icon = "custom_components/mennekes_amtron_rtu/brand/icon.png"
    artwork = (ROOT / icon).read_bytes() if source_ref is None else run(
        "git", "show", f"{source_ref}:{icon}"
    )
    for name in ("icon.png", "logo.png"):
        files[prefix + name] = artwork
    title = "Mennekes Amtron"
    url = f"https://github.com/{info['repository']}#{CATALOG_BRANCH}"
    files["repository.yaml"] = yaml.safe_dump({"name": title, "url": url}).encode()
    files["README.md"] = (
        f"# {title}\n\nInstall the Modbus service from `{url}`.\n\n"
        f"App version: {info['version']}. Source release: [{info['source_tag']}](https://github.com/{info['repository']}/releases/tag/{info['source_tag']}).\n"
        "Supervisor builds the app locally. Installation and updates require internet access.\n\n"
        f"[Setup and first charge](https://github.com/{info['repository']}/blob/{info['source_tag']}/docs/guide/README.md#setup)\n"
    ).encode()
    files["release.json"] = (
        json.dumps(metadata, sort_keys=True, indent=2) + "\n"
    ).encode()
    return files


def verify_catalog_tree(repository: str, commit: str, files: dict[str, bytes]) -> None:
    """Bind every installed catalog file to its reviewed content, not just metadata."""
    tree = api(repository, f"git/trees/{commit}?recursive=1")
    if tree is None or tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
        raise ValueError("app catalog tree is incomplete")
    expected = {
        path: hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content, usedforsecurity=False).hexdigest()
        for path, content in files.items()
    }
    observed = {}
    for item in tree["tree"]:
        if not isinstance(item, dict):
            raise ValueError("invalid app catalog tree entry")
        if item.get("type") == "tree" and item.get("mode") == "040000":
            continue
        path = item.get("path")
        if (
            not isinstance(path, str) or path in observed
            or item.get("type") != "blob" or item.get("mode") != "100644"
        ):
            raise ValueError("app catalog file types or paths differ")
        observed[path] = item.get("sha")
    if observed != expected:
        raise ValueError("app catalog files differ from the original release")


def verify_existing_catalog(info: dict[str, str], digest: str) -> None:
    """Verify an unchanged app using its original source, including its old docs."""
    reference = api(info["repository"], f"git/ref/heads/{CATALOG_BRANCH}")
    if reference is None:
        raise ValueError("app catalog reference is missing")
    files = catalog_files(info, digest, source_ref=info["commit"])
    verify_catalog_tree(info["repository"], reference["object"]["sha"], files)


def check_forward(
    previous: dict[str, Any], info: dict[str, str], digest: str,
) -> bool:
    """Refuse downgrades and any changed content under an existing version."""
    metadata = _release_metadata(info, digest)
    validate_catalog(previous, info["repository"])
    old, new = Version(previous["version"]), Version(info["version"])
    if old > new:
        raise ValueError("refusing to downgrade an app catalog")
    if old == new:
        if previous != metadata:
            raise ValueError("existing catalog release differs; refusing replacement")
        return False
    return True


def publish(info: dict[str, str], digest: str) -> None:
    repository = info["repository"]
    if remote_commit(repository, info["source_tag"]) != info["commit"]:
        raise ValueError("release tag changed before catalog publication")
    if digest != "sha256:" + fingerprint(info["commit"]):
        raise ValueError("app source differs from the release plan")
    files = catalog_files(info, digest, source_ref=info["commit"])
    current = api(repository, f"git/ref/heads/{CATALOG_BRANCH}", missing_ok=True)
    parent = current["object"]["sha"] if current is not None else None
    if parent is not None:
        contents = api(repository, f"contents/release.json?ref={parent}")
        if contents is None:
            raise ValueError("existing catalog has no release identity")
        previous = json.loads(base64.b64decode(contents["content"]))
        if not isinstance(previous, dict):
            raise ValueError("existing catalog has an invalid release identity")
        if not check_forward(previous, info, digest):
            verify_catalog_tree(repository, parent, files)
            return
    _publish_catalog(info, files, parent)


def _publish_catalog(
    info: dict[str, str], files: dict[str, bytes], parent: str | None
) -> None:
    """Advance one reviewed target; completed targets are skipped on a rerun."""
    repository = info["repository"]
    tree_items = []
    for path, content in sorted(files.items()):
        item = {"path": path, "mode": "100644", "type": "blob"}
        if path.endswith(".png"):
            blob = api(
                repository,
                "git/blobs",
                {"encoding": "base64", "content": base64.b64encode(content).decode()},
            )
            if blob is None:
                raise ValueError("catalog image blob was not created")
            item["sha"] = blob["sha"]
        else:
            item["content"] = content.decode()
        tree_items.append(item)
    tree = api(repository, "git/trees", {"tree": tree_items})
    if tree is None:
        raise ValueError("catalog tree was not created")
    commit = api(
        repository,
        "git/commits",
        {
            "message": f"Publish Modbus service {info['version']}",
            "tree": tree["sha"],
            "parents": [parent] if parent is not None else [],
        },
    )
    if commit is None:
        raise ValueError("catalog commit was not created")
    if parent is None:
        api(
            repository,
            "git/refs",
            {"ref": f"refs/heads/{CATALOG_BRANCH}", "sha": commit["sha"]},
        )
    else:
        # Update explicitly without force: a racing publication must fail rather
        # than overwrite an intervening catalog. No source-branch PR is created.
        result = subprocess.run(
            [
                "gh",
                "api",
                "--method",
                "PATCH",
                f"repos/{repository}/git/refs/heads/{CATALOG_BRANCH}",
                "--input",
                "-",
            ],
            input=json.dumps({"sha": commit["sha"], "force": False}).encode(),
            capture_output=True,
            check=False,
        )
        if result.returncode:
            raise ValueError("catalog changed concurrently; refusing a forced update")
    updated = api(repository, f"git/ref/heads/{CATALOG_BRANCH}")
    if updated is None or updated["object"]["sha"] != commit["sha"]:
        raise ValueError("catalog publication was not confirmed")
    verify_catalog_tree(repository, commit["sha"], files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--digest", required=True)
    args = parser.parse_args()
    try:
        info = release_info(args.repository, args.tag)
        publish(info, args.digest)
    except (ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        sys.stderr.write(f"Catalog publication stopped: {error}\n")
        return 1
    sys.stdout.write(f"Catalog verified or advanced ({CATALOG_BRANCH}) for {info['version']}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
