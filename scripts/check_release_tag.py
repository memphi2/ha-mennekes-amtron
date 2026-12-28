#!/usr/bin/env python3
"""Verify that a release tag matches the integration version."""

from __future__ import annotations

import argparse
import sys

from check_reporting import report_failures
from manifest_version import read_integration_version
from release_version import validate_tag


def main() -> int:
    """Compare the release tag with the manifest version."""

    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    args = parser.parse_args()

    failures = check_tag(args.tag)
    return report_failures(failures, f"Release tag {args.tag} validated")


def check_tag(tag: str) -> list[str]:
    """Return every disagreement between a tag and the manifest version."""

    version = read_integration_version()
    try:
        validate_tag(tag)
    except ValueError as error:
        return [str(error)]
    if tag[1:] != version:
        return [
            f"release tag {tag!r} does not match manifest version {version!r}"
        ]
    return []


if __name__ == "__main__":
    sys.exit(main())
