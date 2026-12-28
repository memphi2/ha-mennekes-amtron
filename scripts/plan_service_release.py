"""Plan app publication from reviewed source inputs."""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from packaging.version import Version
from publish_service_catalog import SHA, api, validate_catalog, verify_existing_catalog
from release_check import remote_commit
from release_version import CATALOG_BRANCH, DEFAULT_REPOSITORY
from service_inputs import ROOT, fingerprint, git, minimum_service_version, release_info


@dataclass(frozen=True)
class ServicePlan:
    """The immutable app identity and only the publication work still needed."""

    info: dict[str, str]
    catalog_required: bool
    digest: str


def read_catalog(repository: str) -> dict[str, str] | None:
    """Pin the metadata read to one branch commit, never two mutable reads."""
    ref = api(repository, f"git/ref/heads/{CATALOG_BRANCH}", missing_ok=True)
    if ref is None:
        return None
    reference = ref.get("object")
    if not isinstance(reference, dict):
        raise ValueError("invalid app catalog reference")
    commit = reference.get("sha", "")
    if not isinstance(commit, str) or not SHA.fullmatch(commit):
        raise ValueError("invalid app catalog commit")
    result = api(repository, f"contents/release.json?ref={commit}")
    if result is None or result.get("encoding") != "base64" or not isinstance(result.get("content"), str):
        raise ValueError("app catalog release metadata is missing")
    value = json.loads(base64.b64decode(result["content"], validate=False))
    if not isinstance(value, dict):
        raise ValueError("invalid app catalog release metadata")
    return validate_catalog(value, repository)


def decide(
    info: dict[str, str], inputs: str, minimum: str,
    previous: dict[str, str] | None, previous_inputs: str | None,
) -> bool:
    """Return whether a new app publication is needed, without registry access."""
    version = Version(info["version"])
    if version < Version(minimum):
        raise ValueError("selected service version is below the integration minimum")
    if previous is not None:
        old = Version(previous["version"])
        if version < old:
            raise ValueError("refusing to downgrade the published app")
        if version == old:
            if inputs != previous_inputs:
                raise ValueError("app inputs changed; increase the independent service version")
            return False
        if inputs == previous_inputs:
            raise ValueError("app version changed without relevant app changes")
    return True


def _source_info(previous: dict[str, str]) -> dict[str, str]:
    return {key: previous[key] for key in (
        "repository", "version", "commit", "source_tag", "channel"
    )}


def plan(repository: str, tag: str) -> ServicePlan:
    """Verify source, minimum version and existing provenance before any build."""
    info = release_info(repository, tag)
    if git(ROOT, "status", "--porcelain").strip():
        raise ValueError("commit all source changes before planning a release")
    if remote_commit(repository, tag) != info["commit"]:
        raise ValueError("release tag changed before app planning")
    inputs = fingerprint(info["commit"])
    previous = read_catalog(repository)
    previous_inputs = None
    if previous is not None:
        if remote_commit(repository, previous["source_tag"]) != previous["commit"]:
            raise ValueError("published app source tag no longer matches its catalog")
        git(ROOT, "merge-base", "--is-ancestor", previous["commit"], info["commit"])
        previous_inputs = fingerprint(previous["commit"])
    publish = decide(info, inputs, minimum_service_version(), previous, previous_inputs)
    digest = "sha256:" + inputs
    if not publish:
        if previous is None:
            raise ValueError("cannot reuse a service without a prior catalog identity")
        original = _source_info(previous)
        if digest != previous["digest"]:
            raise ValueError("published app source differs from its catalog")
        verify_existing_catalog(original, digest)
        return ServicePlan(original, False, digest)
    return ServicePlan(info, True, digest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=DEFAULT_REPOSITORY)
    parser.add_argument("--tag", required=True)
    args = parser.parse_args()
    try:
        result = plan(args.repository, args.tag)
        if output := os.environ.get("GITHUB_OUTPUT"):
            with Path(output).open("a") as stream:
                stream.write(
                    f"catalog_required={str(result.catalog_required).lower()}\n"
                    f"digest={result.digest}\n"
                )
        sys.stdout.write(json.dumps(asdict(result), sort_keys=True) + "\n")
    except (ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        sys.stderr.write(f"Service release planning stopped: {error}\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
