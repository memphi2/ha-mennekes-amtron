#!/usr/bin/env python3
"""Export a local Supervisor app/Docker build context from the shared driver."""

from __future__ import annotations

import argparse
import tomllib
from pathlib import Path

from git_inventory import GitTree, package_files

ROOT = Path(__file__).resolve().parents[1]
APP_DOCS = ("README.md", "DOCS.md", "CHANGELOG.md")
BUILD_FILES = (
    "pyproject.toml", "requirements-service.txt", "LICENSE", "NOTICE",
    "modbus_service/THIRD_PARTY_NOTICES.txt",
)
# Supervisor owns /data and writes options.json for root alone, so the app
# cannot use the image's own user. Its root holds no capability: the AppArmor
# profile grants none, and the service gives up what is left at its start.
SUPERVISOR_USER = "USER root\n"


def app_files(root: Path, ref: str | None = None) -> dict[str, bytes]:
    """Use one allowlist for a local checkout and an immutable catalog source."""
    tree = GitTree(root, ref) if ref is not None else None

    def read(sources: dict[str, str]) -> dict[str, bytes]:
        if tree is None:
            return {name: (root / path).read_bytes() for name, path in sources.items()}
        contents = tree.read(sources.values())
        return {name: contents[path] for name, path in sources.items()}

    files = read({
        **{name: f"modbus_service/{name}" for name in ("config.yaml", "apparmor.txt", *APP_DOCS)},
        **{name: name for name in (*BUILD_FILES, "Dockerfile")},
    })
    files["Dockerfile"] = files["Dockerfile"].rstrip() + b"\n" + SUPERVISOR_USER.encode()
    packaging = tomllib.loads(files["pyproject.toml"].decode())["tool"]["setuptools"]
    device = packaging["package-dir"]["amtron_device"]
    assets = packaging["package-data"]["amtron_device"]
    sources = {}
    for directory, target, patterns in (
        ("modbus_service/translations", "translations", ("*.yaml",)),
        (device, device, ("*.py", *assets)),
    ):
        if tree is None:
            names = list(package_files(root / directory))
        else:
            names = [Path(path).relative_to(directory) for path in tree.entries if path.startswith(directory + "/")]
        for relative in names:
            if any(relative.full_match(pattern) for pattern in patterns):
                sources[f"{target}/{relative}"] = f"{directory}/{relative}"
    files.update(read(sources))
    return files


def export(destination: Path) -> None:
    """Create a new build context, refusing to overwrite an existing directory."""
    destination.mkdir(parents=True, exist_ok=False)
    for name, data in app_files(ROOT).items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    export(args.output)


if __name__ == "__main__":
    main()
