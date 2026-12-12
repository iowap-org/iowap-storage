"""``_safe_path`` — the single path-traversal security boundary for all 13
storage/backup handlers (IOWAP-STORAGE-02: 0 test coverage before T-209).

Rejected cases must raise ``ValueError("path traversal attempt")``;
accepted cases must resolve strictly inside the storage base after full
``..``/symlink resolution. Every test passes an explicit temp base — the
module-level ``STORAGE_PATH`` default is never touched.

Run directly: python3 test_safe_path.py   (exit 0 = pass)
Also importable as pytest module (``conftest.py`` puts handlers/ on
sys.path).
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

# Self-run bootstrap (same as test_t005d_read_payload.py): handlers live
# as flat scripts and import each other by bare module name.
_HANDLERS_DIR = Path(__file__).resolve().parent / "handlers"
sys.path.insert(0, str(_HANDLERS_DIR))

from _common import _safe_path  # noqa: E402

# (case_id, caller-supplied target) → must raise ValueError.
REJECT_CASES = [
    ("dotdot_parent", "../outside.txt"),
    ("dotdot_deep", "legit/subdir/../../../out.txt"),
    ("dotdot_only", ".."),
    ("absolute_path", "/etc/passwd"),
    ("absolute_root", "/"),
    ("absolute_then_dotdot", "/tmp/../etc/passwd"),
]

# (case_id, target, expected path relative to base; None → mirror target).
KEEP_CASES = [
    ("nested_legit", "projects/2026/file.png", "projects/2026/file.png"),
    ("single_legit", "file.txt", "file.txt"),
    ("dotdot_stays_inside", "legit/sub/../sub/data.bin", "legit/sub/data.bin"),
    ("tilde_home_not_expanded", "~/secret.txt", "~/secret.txt"),
    ("tilde_user_not_expanded", "~user/secret.txt", "~user/secret.txt"),
    ("empty_string_returns_base", "", "."),
    ("none_returns_base", None, "."),
]


def _tmpbase(tmp: str) -> Path:
    """Create a sandbox storage base inside ``tmp``."""
    base = Path(tmp) / "storage"
    base.mkdir()
    return base


def _expect_reject(base: Path, target: object) -> None:
    try:
        _safe_path(target, base=base)
    except ValueError as exc:
        assert "path traversal attempt" in str(exc)
    else:
        raise AssertionError(f"expected traversal refusal: {target!r}")


def _expect_keep(base: Path, target: object, expected_rel: str | None) -> None:
    resolved_base = base.resolve()
    found = _safe_path(target, base=base)
    assert found.is_relative_to(resolved_base), (found, resolved_base)
    expected = Path(expected_rel if expected_rel is not None else str(target))
    assert found.relative_to(resolved_base) == expected, (found, expected)


@pytest.mark.parametrize(
    "target",
    [target for _, target in REJECT_CASES],
    ids=[case_id for case_id, _ in REJECT_CASES],
)
def test_safe_path_rejects(target):
    with tempfile.TemporaryDirectory() as tmp:
        _expect_reject(_tmpbase(tmp), target)


@pytest.mark.parametrize(
    "target,expected_rel",
    [(target, expected_rel) for _, target, expected_rel in KEEP_CASES],
    ids=[case_id for case_id, _, _ in KEEP_CASES],
)
def test_safe_path_keeps_inside_base(target, expected_rel):
    with tempfile.TemporaryDirectory() as tmp:
        _expect_keep(_tmpbase(tmp), target, expected_rel)


def test_symlink_escape_rejected():
    """A symlink inside the base pointing outside must be refused.

    ``_safe_path`` resolves symlinks, so ``link/secret.txt`` through
    ``link -> <tmp>/outside`` escapes the base and raises — the
    symlink-traversal guard the review verified live (IOWAP-STORAGE-02).
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        outside = tmp_path / "outside"
        outside.mkdir()
        base = _tmpbase(tmp)
        (base / "link").symlink_to(outside, target_is_directory=True)
        _expect_reject(base, "link/secret.txt")
        # also when the escape is reached through a legit directory component
        (base / "sub").mkdir()
        (base / "sub" / "escape").symlink_to(outside, target_is_directory=True)
        _expect_reject(base, "sub/escape/secret.txt")


def test_symlink_inside_base_accepted():
    """A symlink resolving strictly INSIDE the base stays valid."""
    with tempfile.TemporaryDirectory() as tmp:
        base = _tmpbase(tmp)
        real_dir = base / "real"
        real_dir.mkdir()
        (base / "alias_dir").symlink_to(real_dir, target_is_directory=True)
        assert _safe_path("alias_dir/data.bin", base=base) == (
            real_dir / "data.bin"
        ).resolve()
        (real_dir / "keep.txt").write_text("x")
        (base / "alias_file").symlink_to(real_dir / "keep.txt")
        assert _safe_path("alias_file", base=base) == (real_dir / "keep.txt").resolve()


if __name__ == "__main__":
    for case_id, target in REJECT_CASES:
        with tempfile.TemporaryDirectory() as tmp:
            _expect_reject(_tmpbase(tmp), target)
        print("PASS", case_id)
    for case_id, target, expected_rel in KEEP_CASES:
        with tempfile.TemporaryDirectory() as tmp:
            _expect_keep(_tmpbase(tmp), target, expected_rel)
        print("PASS", case_id)
    test_symlink_escape_rejected()
    print("PASS", test_symlink_escape_rejected.__name__)
    test_symlink_inside_base_accepted()
    print("PASS", test_symlink_inside_base_accepted.__name__)
    print(f"{len(REJECT_CASES) + len(KEEP_CASES) + 2} _safe_path boundary tests passed")
