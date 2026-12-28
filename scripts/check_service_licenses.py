"""Verify the reviewed project and dependency notices in the offline app image."""

import hashlib
import sys
from importlib.metadata import distributions
from pathlib import Path

PROJECT = "mennekes-amtron-modbus-service"
PROJECT_FILES = {
    "LICENSE": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
    "NOTICE": "083151bc9336cc2853fbb6ed0b4273ef1b47e5ae34c01669bb1081cb19a8dfb3",
    "THIRD_PARTY_NOTICES.txt": "2e8741da3bbc05977f4ce38cf03b027be4e3224ed3d43c871e1106c60be70aa5",
}
# Hash the sorted file names and contents, including nested vendored notices.
# pySerial 3.5 omits its license. The pinned supplemental file contains it.
REVIEWED = {
    "aiohappyeyeballs": ("2.7.1", "e351bf67d51d7cf5ad95fbd06909c383dc21bbdcdaf21c4b26b911a37d1a9c99"),
    "aiohttp": ("3.14.5", "f590386c429eb41a170608dc65f1f3f078279f743bf615bad13d10b7149b168b"),
    "aiosignal": ("1.4.0", "9a789e3f953b86a89e2cf3acfbe291dcbe5affea88b652caeb2b3ca0df79707a"),
    "attrs": ("26.1.0", "f6e5599f298b2888361aeaa423149cbd9ff1215e6da81d44904299e43392cbe4"),
    "cffi": ("2.1.1", "99831eb10fe894872b8605ae8c4a1689d3ac1fc3cc3bd750e7f5bf68464fc2d6"),
    "cryptography": ("50.0.2", "424f8cceb3ba7e6f3546fffbd7fe8970a13c87ae73ace03f4654dbe20e505dfd"),
    "frozenlist": ("1.8.0", "118c781dfff61c9ca0df0854cca89b650d473d9cabc01cc6f16ab0783874f6d1"),
    "idna": ("3.22", "ec6545358b65fd9ce3aaeb2ae1798dd56feb719eb2d3ac7ae53adc194a2156a8"),
    "multidict": ("7.3.0", "815c47361ed01ec2a555fb0297a75a89454130b618d72ad9b6dd7b9c98837756"),
    "propcache": ("0.5.4", "12b0502791efdc6afd19a0dacfebc9b9f47a4ace8c545b23f37a64b614cc4913"),
    "pycparser": ("3.12", "d5911e0245936bc486a21fbac72f3dd172c355c1218586ce69ec2d57bed80410"),
    "pymodbus": ("3.13.1", "50fad8a6025934327e2089cbda72dc9cd4a392e5f8f08a7d48360b216412b10d"),
    "pyserial": ("3.5", None),
    "setuptools": ("84.2.1", "d95e61a3da67d39b4a8ede8f899bca22f9192bf9d95c0d9e30e1064e27d23974"),
    "yarl": ("1.25.1", "eecd2471067fe24f9fc0c6b05ad5d463575e413328e0475cd11882e58a3885df"),
}


def notice_digest(files: dict[str, bytes]) -> str | None:
    digest = hashlib.sha256()
    for path, data in sorted(files.items()):
        if not data.strip():
            sys.exit(f"Empty notice: {path}")
        digest.update(path.encode() + b"\0" + hashlib.sha256(data).digest())
    return digest.hexdigest() if files else None


def verify_project(root: Path) -> None:
    for name, expected in PROJECT_FILES.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
            sys.exit(f"Review changes to {name} before updating its digest")


def verify_packages() -> None:
    found = set()
    for dist in distributions():
        name = dist.name.lower()
        if name in found:
            sys.exit(f"Duplicate distribution: {name}")
        found.add(name)
        files = {
            str(path): Path(path.locate()).read_bytes()
            for path in dist.files or ()
            if path.name.lower().startswith(("license", "copying", "notice"))
        }
        digest = notice_digest(files)
        if name == PROJECT:
            for filename in ("LICENSE", "NOTICE"):
                if not any(
                    path.endswith(f".dist-info/licenses/{filename}")
                    and hashlib.sha256(data).hexdigest() == PROJECT_FILES[filename]
                    for path, data in files.items()
                ):
                    sys.exit(f"Incorrect {filename} in service wheel")
        elif name == "pip":
            if not digest:
                sys.exit("Missing pip license in the Python base image")
        elif REVIEWED.get(name) != (dist.version, digest):
            sys.exit(f"Unreviewed distribution or changed notices: {name} {dist.version}")
    missing = (set(REVIEWED) | {PROJECT}) - found
    if missing:
        sys.exit(f"Missing distributions: {sorted(missing)}")


def main() -> None:
    verify_project(Path("/app"))
    verify_packages()
    manifests = list(Path("/var/lib/dpkg/info").glob("*.list"))
    if not manifests:
        sys.exit("Missing Debian package inventory")
    for manifest in manifests:
        package = manifest.name.split(":")[0].removesuffix(".list")
        copyright_file = Path("/usr/share/doc") / package / "copyright"
        if not copyright_file.is_file() or not copyright_file.read_bytes().strip():
            sys.exit(f"Missing Debian copyright for {package}")
    sys.stdout.write(f"Verified Python notices and {len(manifests)} Debian copyright files\n")


if __name__ == "__main__":
    main()
