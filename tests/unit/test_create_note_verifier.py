"""The create_note verifier reads the vault itself; it never calls the write handler."""

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from packages.verification.create_note import CreateNoteVerifier, VaultNoteReader
from packages.verification.models import VerificationResult, VerificationStatus

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
PATH = "Inbox/2026-01-02-buy-milk-3f2a9c1e.md"
CONTENT = "# Buy milk\n\ntwo litres\n"
SHA = hashlib.sha256(CONTENT.encode()).hexdigest()


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    (tmp_path / "Inbox").mkdir()
    return tmp_path


def verifier(vault: Path) -> CreateNoteVerifier:
    return CreateNoteVerifier(VaultNoteReader(vault), clock=lambda: NOW)


async def check(v: CreateNoteVerifier, path: str = PATH, sha: str = SHA) -> VerificationResult:
    return await v.verify(
        work_order_id=uuid4(),
        idempotency_key="k",
        expected={"path": path, "content_sha256": sha, "title": "Buy milk", "body": "two litres"},
    )


async def test_the_note_is_there_with_the_expected_content(vault: Path) -> None:
    (vault / PATH).write_text(CONTENT, encoding="utf-8", newline="\n")
    result = await check(verifier(vault))
    assert result.status is VerificationStatus.PASSED
    assert result.reason == "verified"
    assert result.evidence == {"found": True, "content_matches": True}


async def test_a_missing_note_fails(vault: Path) -> None:
    result = await check(verifier(vault))
    assert result.status is VerificationStatus.FAILED
    assert result.reason == "note_missing"
    assert result.evidence == {"found": False}


async def test_a_different_note_at_the_path_fails_and_is_left_alone(vault: Path) -> None:
    (vault / PATH).write_text("# Mine\n\nsomething else\n", encoding="utf-8")
    result = await check(verifier(vault))
    assert result.status is VerificationStatus.FAILED
    assert result.reason == "note_mismatch"
    assert result.evidence == {"found": True, "content_matches": False}
    assert (vault / PATH).read_text(encoding="utf-8") == "# Mine\n\nsomething else\n"


async def test_a_read_error_is_inconclusive_with_only_the_exception_type(
    vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (vault / PATH).write_text(CONTENT, encoding="utf-8")

    def boom(self: Path, *args: object, **kwargs: object) -> str:
        raise PermissionError("C:\\secret\\path")

    monkeypatch.setattr(Path, "read_text", boom)
    result = await check(verifier(vault))
    assert result.status is VerificationStatus.INCONCLUSIVE
    assert result.reason == "PermissionError"
    assert "secret" not in repr(result)


@pytest.mark.parametrize(
    "path",
    [
        "../outside.md",
        "Inbox/../outside.md",
        "Notes/x.md",
        "Inbox/sub/x.md",
        "/etc/passwd",
        "Inbox/x.txt",
    ],
)
async def test_a_path_outside_inbox_is_never_read(vault: Path, path: str) -> None:
    (vault.parent / "outside.md").write_text(CONTENT, encoding="utf-8")
    result = await check(verifier(vault), path=path)
    assert result.status is VerificationStatus.FAILED
    assert result.reason == "note_missing"


async def test_a_link_at_the_note_path_is_not_followed(
    vault: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "real.md"
    elsewhere.write_text(CONTENT, encoding="utf-8")
    try:
        os.symlink(elsewhere, vault / PATH)
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create symlinks")
    result = await check(verifier(vault))
    assert result.status is VerificationStatus.FAILED
    assert result.reason == "note_missing"


async def test_missing_expected_values_fail_rather_than_pass(vault: Path) -> None:
    (vault / PATH).write_text(CONTENT, encoding="utf-8")
    result = await verifier(vault).verify(work_order_id=uuid4(), idempotency_key="k", expected={})
    assert result.status is VerificationStatus.FAILED
