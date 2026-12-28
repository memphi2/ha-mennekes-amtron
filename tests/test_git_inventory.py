"""Git batch reads must keep object boundaries and report invalid inputs."""

from unittest.mock import Mock

import pytest

from scripts import git_inventory as inventory

OID = "a" * 40


def test_binary_and_duplicate_blobs_use_one_request(tmp_path, monkeypatch):
    empty = "b" * 40
    payload = b"\0\n\xff\r\n" + f"{empty} blob 0\n".encode()
    reply = f"{OID} blob {len(payload)}\n".encode() + payload + f"\n{empty} blob 0\n\n".encode()
    git = Mock(return_value=reply)
    monkeypatch.setattr(inventory, "git", git)
    assert inventory.read_blobs(tmp_path, []) == {}
    assert inventory.read_blobs(tmp_path, iter([OID, OID, empty])) == {OID: payload, empty: b""}
    git.assert_called_once_with(tmp_path, "cat-file", "--batch", data=f"{OID}\n{empty}\n".encode())


@pytest.mark.parametrize("oid", ["HEAD", "abcd", "g" * 40, f"{OID}\n{OID}"])
def test_non_object_ids_are_rejected_before_starting_git(tmp_path, monkeypatch, oid):
    git = Mock()
    monkeypatch.setattr(inventory, "git", git)
    with pytest.raises(ValueError, match="object IDs"):
        inventory.read_blobs(tmp_path, [oid])
    git.assert_not_called()


@pytest.mark.parametrize("response", [
    "",
    f"{OID} missing\n",
    f"{'b' * 40} blob 1\nx\n",
    f"{OID} tree 1\nx\n",
    f"{OID} blob -1\n",
    f"{OID} blob 2\nx\n",
    f"{OID} blob 1\nx",
    f"{OID} blob 1\nx\ntrailing",
])
def test_bad_batch_data_is_never_returned(tmp_path, monkeypatch, response):
    monkeypatch.setattr(inventory, "git", Mock(return_value=response.encode()))
    with pytest.raises(ValueError, match="Git"):
        inventory.read_blobs(tmp_path, [OID])
