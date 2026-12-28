"""Only stable versions can be published."""

import pytest

from scripts.release_version import validate_tag, validate_version


@pytest.mark.parametrize("version", ["1.1.0", "1.12.30", "2.0.0"])
def test_stable_release(version):
    assert validate_version(version) == version
    validate_tag(f"v{version}")


@pytest.mark.parametrize(
    "version",
    [
        "main",
        "01.2.3",
        "1.1.0b1",
        "1.1.0rc1",
        "1.1.0-dev",
        "1.1.0+local",
        "1.1.0\n",
        "../../main",
        "1.1.0;command",
    ],
)
def test_invalid_versions_never_reach_commands_or_catalog_refs(version):
    with pytest.raises(ValueError, match="expected"):
        validate_version(version)


def test_tag_prefix_is_required():
    with pytest.raises(ValueError, match="start with v"):
        validate_tag("1.1.0")
