"""Check the app inventory against the source tree before building an image."""

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from packaging.requirements import Requirement

from scripts import check_service_licenses as licenses

ROOT = Path(__file__).resolve().parents[1]
SUPPLEMENT = ROOT / "modbus_service/THIRD_PARTY_NOTICES.txt"


def test_notice_inventory_matches_service_lock():
    requirements = [
        Requirement(line.split()[0])
        for line in (ROOT / "requirements-service.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    reviewed = {
        f"{name}=={version}" for name, (version, _) in licenses.REVIEWED.items()
    }
    assert reviewed == {f"{req.name}{req.specifier}" for req in requirements}
    assert reviewed == {
        line.split()[0] for line in SUPPLEMENT.read_text().splitlines() if "==" in line
    }


@pytest.mark.parametrize("filename", licenses.PROJECT_FILES)
def test_project_notice_changes_require_review(tmp_path, filename):
    for source in (ROOT / "LICENSE", ROOT / "NOTICE", SUPPLEMENT):
        shutil.copyfile(source, tmp_path / source.name)
    licenses.verify_project(tmp_path)
    (tmp_path / filename).write_text("changed")
    with pytest.raises(SystemExit, match=filename):
        licenses.verify_project(tmp_path)


def test_dependency_notice_changes_require_review(monkeypatch, tmp_path):
    notice = tmp_path / "NOTICE"
    notice.write_bytes(b"original")
    dist = SimpleNamespace(
        name="example",
        version="1",
        files=[SimpleNamespace(name="NOTICE", locate=lambda: notice)],
    )
    monkeypatch.setattr(licenses, "distributions", lambda: [dist])
    with pytest.raises(SystemExit, match="Unreviewed"):
        licenses.verify_packages()
    digest = licenses.notice_digest({str(dist.files[0]): b"original"})
    monkeypatch.setattr(licenses, "REVIEWED", {"example": ("1", digest)})
    with pytest.raises(SystemExit, match="Missing distributions"):
        licenses.verify_packages()
    notice.write_bytes(b"modified")
    with pytest.raises(SystemExit, match="changed notices"):
        licenses.verify_packages()
    notice.write_bytes(b" ")
    with pytest.raises(SystemExit, match="Empty notice"):
        licenses.verify_packages()
