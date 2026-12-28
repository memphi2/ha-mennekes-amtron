"""Git index paths and immutable build inputs."""

import os
import re
import subprocess
from collections.abc import Iterable
from io import BytesIO
from pathlib import Path


def tracked_files(directory: Path) -> list[Path]:
    """Return paths relative to directory, preserving unusual file names."""
    output = subprocess.check_output(["git", "ls-files", "-z", "--", "."], cwd=directory)
    return [Path(os.fsdecode(name)) for name in output.split(b"\0") if name]


def package_files(directory: Path) -> dict[Path, Path]:
    """Map indexed names to working-tree files without following external links."""
    root = directory.resolve()
    files = {}
    for relative in tracked_files(directory):
        source = directory / relative
        if source.is_symlink() or not source.resolve().is_relative_to(root):
            raise ValueError(f"Unexpected link in package: {relative}")
        files[relative] = source
    if not files:
        raise ValueError(f"No tracked files in {directory}")
    return files


def git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    result = subprocess.run(["git", *args], cwd=root, input=data, capture_output=True, check=False)
    if result.returncode:
        raise ValueError("cannot read the source revision")
    return result.stdout


def read_blobs(root: Path, object_ids: Iterable[str]) -> dict[str, bytes]:
    """Read each unique Git blob once, matching binary payloads by ID and length."""
    ids = list(dict.fromkeys(object_ids))
    if not ids:
        return {}
    if any(not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", oid) for oid in ids):
        raise ValueError("expected full Git object IDs")
    request = ("\n".join(ids) + "\n").encode("ascii")
    response = BytesIO(git(root, "cat-file", "--batch", data=request))
    blobs = {}
    for oid in ids:
        header = response.readline()
        match = re.fullmatch(rb"(\w+) blob ([0-9]{1,18})\n", header)
        if not match or match[1] != oid.encode("ascii"):
            raise ValueError("unexpected Git blob header")
        size = int(match[2])
        content = response.read(size)
        if len(content) != size or response.read(1) != b"\n":
            raise ValueError("truncated or malformed Git blob")
        blobs[oid] = content
    if response.read(1):
        raise ValueError("unexpected trailing Git data")
    return blobs


class GitTree:
    """Resolve the source once so all reads use the same tree."""

    def __init__(self, root: Path, ref: str) -> None:
        self.root = root
        commit = git(root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()
        self.entries: dict[str, tuple[str, str, str]] = {}
        for record in git(root, "ls-tree", "-rz", commit).split(b"\0"):
            if record:
                metadata, path = record.split(b"\t", 1)
                mode, kind, oid = metadata.decode().split()
                self.entries[path.decode()] = (mode, kind, oid)

    def read(self, paths: Iterable[str]) -> dict[str, bytes]:
        """Only regular files are permitted in a release."""
        ids = {}
        for path in paths:
            mode, kind, oid = self.entries.get(path, ("", "", ""))
            if mode not in {"100644", "100755"} or kind != "blob":
                raise ValueError(f"release input is missing or not a regular file: {path}")
            ids[path] = oid
        blobs = read_blobs(self.root, ids.values())
        return {path: blobs[oid] for path, oid in ids.items()}
