#!/usr/bin/env python3
"""Run the CI checks locally or select one part for a CI job.

``--skip-typing`` leaves the strict typing gate out. Home Assistant moved
its own flow and service annotations from voluptuous to probatio in 2026.10,
so one source file cannot satisfy ``mypy --strict`` against both ends of the
supported range. CI therefore type-checks against the latest stable HA
(and weekly preview), and uses the minimum matrix entry to prove the integration
still runs. Tests execute once per matrix entry, with coverage enabled.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    """Stop at the first failed command, preserving its exit code."""
    arguments = _parse_arguments()
    static = [
        ("Repository checks", ("scripts/check_repo.py",)),
        ("Legal/provenance audit", ("scripts/check_legal_audit.py",)),
        ("Quality scale checks", ("scripts/check_quality_scale.py",)),
        ("Ruff", ("-m", "ruff", "check", ".")),
        ("Owned API deprecations", ("scripts/check_deprecations.py",)),
    ]
    runtime = [
        ("Register map checks", ("scripts/check_register_map.py",)),
        ("pymodbus requirement check", ("scripts/check_pymodbus_pin.py",)),
        ("Python tests and coverage", ("scripts/check_coverage.py",)),
    ]
    if not arguments.skip_typing:
        runtime.append(("Python typing ratchet", ("scripts/check_typing.py",)))
    steps = []
    if not arguments.runtime_only:
        steps.extend(static)
    if not arguments.static_only:
        steps.extend(runtime)
    for name, args in steps:
        command = (sys.executable, *args)
        sys.stdout.write(f"\n==> {name}\n$ {' '.join(command)}\n")
        sys.stdout.flush()
        result = subprocess.run(command, cwd=ROOT, check=False)
        if result.returncode:
            return result.returncode
    sys.stdout.write("Validation passed\n")
    return 0


def _parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skip-typing",
        action="store_true",
        help=(
            "leave out the strict typing gate, which only matches the "
            "annotations of the current Home Assistant"
        ),
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--static-only", action="store_true", help="run HA-independent checks once")
    group.add_argument("--runtime-only", action="store_true", help="check the installed HA target")
    return parser.parse_args()


if __name__ == "__main__":
    sys.exit(main())
