#!/usr/bin/env python3
"""Build the HACS release archive.

HACS extracts the release directly into
``config/custom_components/mennekes_amtron_rtu/``, so the archive contains
component files at its root. Fixed timestamps and permissions make repeated
builds of the same source byte-for-byte reproducible.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import zipfile
from pathlib import Path

from git_inventory import package_files
from hacs_package import (
    DOMAIN,
    ENGLISH,
    HACS_ZIP_NAME,
    PACKAGE_METADATA,
    integration_files,
)
from manifest_version import read_integration_version

ROOT = Path(__file__).resolve().parents[1]
COMPONENT_SRC = ROOT / "custom_components" / DOMAIN
RELEASE_ROOT = ROOT / ".release"
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


def main() -> int:
    """Build the HACS release archive."""

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for the archive. Defaults to .release.",
    )
    parser.add_argument("--print-path", action="store_true", help="Print only the resulting archive path")
    parser.add_argument("--sync-english", action="store_true", help="Refresh the checkout's English translation")
    args = parser.parse_args()
    if args.sync_english:
        sync_english(COMPONENT_SRC)

    version = read_integration_version()
    output_dir = args.output_dir or RELEASE_ROOT
    hacs_zip = output_dir / HACS_ZIP_NAME
    build_archive(hacs_zip)
    sys.stdout.write(f"{hacs_zip}\n" if args.print_path else f"Built {hacs_zip} for version {version}\n")
    return 0


def sync_english(component: Path) -> None:
    """Update the local copy used when HA runs directly from the checkout."""
    sources = package_files(component)
    source = sources[Path("strings.json")].read_bytes()
    target = sources[Path(ENGLISH)]
    if not target.exists() or target.read_bytes() != source:
        target.write_bytes(source)


def build_archive(output: Path) -> None:
    """Stage each build independently and publish only a complete local ZIP."""

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".amtron-build-", dir=output.parent) as temporary:
        archive = Path(temporary) / HACS_ZIP_NAME
        _write_zip(archive)
        archive.replace(output)


def _write_zip(output: Path) -> None:
    files = integration_files({path.as_posix(): source for path, source in package_files(COMPONENT_SRC).items()})
    files.update({name: ROOT / name for name in PACKAGE_METADATA})
    with zipfile.ZipFile(output, "w") as archive:
        for relative, source in sorted(files.items()):
            archive.writestr(_zip_info(relative), source.read_bytes())


def _zip_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(filename=name, date_time=ZIP_TIMESTAMP)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    return info


if __name__ == "__main__":
    sys.exit(main())
