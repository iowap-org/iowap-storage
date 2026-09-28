"""T-005d storage-handler migration: _read_payload must unwrap the strict
Request Envelope. Regression for t_dc0f0db5 (storage.store failed with
"missing required field: path" under handler_runner 2.3.14).

Run directly: python3 test_t005d_read_payload.py   (exit 0 = pass)
Also importable as pytest module.
"""
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

HANDLERS = Path(__file__).resolve().parent / "handlers"
sys.path.insert(0, str(HANDLERS))

import _common  # noqa: E402


def _feed(stdin_obj):
    return patch.object(sys, "stdin", stdin_obj)


def test_strict_envelope_unwrapped():
    """Strict stdin (>=2.3.13): payload lives under 'input'."""
    env = {"task_id": "task_X", "capability": "storage.store",
           "input": {"path": "a/b.txt", "data_base64": "QQ=="}}
    with _feed(io.StringIO(json.dumps(env))):
        p = _common._read_payload()
    assert p == {"path": "a/b.txt", "data_base64": "QQ=="}, p


def test_flat_stdin_unchanged():
    """Legacy flat stdin (pre-T-005b runners) passes through."""
    flat = {"path": "a/b.txt", "data_base64": "QQ=="}
    with _feed(io.StringIO(json.dumps(flat))):
        p = _common._read_payload()
    assert p == flat, p


def test_mirrored_stdin_unchanged():
    """Mirrored stdin (2.3.12): payload keys at top level + contract keys.

    Contract keys are written LAST by the runner, so top-level payload keys
    win on collision — the discriminator sees task_id+capability+input and
    strips to 'input', which holds the same payload → idempotent result.
    """
    env = {"path": "a/b.txt", "data_base64": "QQ==",
           "task_id": "task_X", "capability": "storage.store",
           "input": {"path": "a/b.txt", "data_base64": "QQ=="}}
    with _feed(io.StringIO(json.dumps(env))):
        p = _common._read_payload()
    assert p == {"path": "a/b.txt", "data_base64": "QQ=="}, p


def test_empty_stdin():
    with _feed(io.StringIO("")):
        assert _common._read_payload() == {}


def test_invalid_json_fails():
    with _feed(io.StringIO("{broken")):
        try:
            _common._read_payload()
        except SystemExit as e:
            assert e.code == 1
        else:
            raise AssertionError("expected _fail SystemExit(1)")


def test_task_without_input_dict_not_stripped():
    """task_id/capability but NO input dict → not an envelope (flat legacy
    task runner payload); must pass through unchanged."""
    flat = {"task_id": "task_X", "capability": "storage.store", "path": "a.txt"}
    with _feed(io.StringIO(json.dumps(flat))):
        p = _common._read_payload()
    assert p == flat, p


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"{len(fns)} tests passed")