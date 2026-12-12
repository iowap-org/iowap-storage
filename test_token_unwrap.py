"""Token-file unwrap (T-209 / IOWAP-STORAGE-01, live-confirmed 401):
``RELAY_TOKEN_FILE`` holds either the bare ``rt_...`` token or the JSON
envelope ``{"token": "rt_..."}`` as written by the token agent.

``store.py`` and ``backup_create.py`` used to paste the raw file content
into the ``Authorization`` header — under envelope tokens that sent
``Bearer {"token": ...}`` and artifact streaming died with 401. Both
paths now read through the shared ``_common._read_relay_token`` and must
accept both layouts; a remaining 401 reports a "token file may be
legacy/plain" hint instead of an opaque download failure.

Run directly: python3 test_token_unwrap.py   (exit 0 = pass)
Also importable as pytest module (``conftest.py`` puts handlers/ on
sys.path).
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

# Self-run bootstrap (same as test_t005d_read_payload.py): handlers live
# as flat scripts and import each other by bare module name.
_HANDLERS_DIR = Path(__file__).resolve().parent / "handlers"
sys.path.insert(0, str(_HANDLERS_DIR))

import backup_create  # noqa: E402
import pytest
import store  # noqa: E402
from _common import _read_relay_token, _unwrap_token  # noqa: E402


def _token_file(tmp: str, content: str) -> Path:
    path = Path(tmp) / "node.token"
    path.write_text(content)
    return path


def test_unwrap_plain_token():
    assert _unwrap_token("rt_plain123") == "rt_plain123"


def test_unwrap_envelope_token():
    assert _unwrap_token('{"token": "rt_env123"}') == "rt_env123"


def test_unwrap_envelope_with_newline():
    assert _unwrap_token('{"token": "rt_env123"}\n') == "rt_env123"


def test_unwrap_envelope_extra_keys():
    assert _unwrap_token('{"token": "rt_env123", "node_id": "BPV83C9X"}') == "rt_env123"


def test_unwrap_broken_json_kept_raw():
    raw = '{"token": oops}'
    assert _unwrap_token(raw) == raw


def test_unwrap_envelope_without_token_key_kept_raw():
    raw = '{"kind": "not-a-token"}'
    assert _unwrap_token(raw) == raw


def test_read_plain_token_stripped():
    with tempfile.TemporaryDirectory() as tmp:
        tf = _token_file(tmp, "  rt_plain123 \n")
        assert _read_relay_token(str(tf)) == "rt_plain123"


def test_read_envelope_token():
    with tempfile.TemporaryDirectory() as tmp:
        tf = _token_file(tmp, '{"token": "rt_env123"}\n')
        assert _read_relay_token(str(tf)) == "rt_env123"


def test_read_missing_token_file_fails_with_contract_error():
    with tempfile.TemporaryDirectory() as tmp:
        missing = str(Path(tmp) / "gone.token")
        buf = io.StringIO()
        with patch.object(sys, "stdout", buf):
            try:
                _read_relay_token(missing)
            except SystemExit as exc:
                assert exc.code == 1
            else:
                raise AssertionError("expected _fail SystemExit(1)")
        assert "cannot read RELAY_TOKEN_FILE" in json.loads(buf.getvalue())["error"]


# --- handler-level artifact streaming against a scripted httpx stand-in ---

_STATE = {"status": 200}
_LAST_REQUEST: dict = {}


class _FakeResponse:
    def __init__(self, status_code: int):
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_bytes(self, chunk_size: int = 1024):
        yield b"hello "
        yield b"artifact"


class _FakeHttpx:
    """``httpx`` stand-in: records the request, plays back ``_STATE``."""

    @staticmethod
    def stream(method, url, headers=None, follow_redirects=True, timeout=None):
        _LAST_REQUEST.update(method=method, url=url, headers=dict(headers or {}))

        class _CM:
            def __enter__(self):
                return _FakeResponse(_STATE["status"])

            def __exit__(self, *exc):
                return False

        return _CM()


@contextmanager
def _installed_fake_httpx(status: int):
    """Swap ``httpx`` in sys.modules for the fake; restore afterwards."""
    saved = sys.modules.get("httpx")
    _LAST_REQUEST.clear()
    _STATE["status"] = status
    sys.modules["httpx"] = _FakeHttpx
    try:
        yield _LAST_REQUEST
    finally:
        if saved is None:
            sys.modules.pop("httpx", None)
        else:
            sys.modules["httpx"] = saved


def _expect_fail(fn) -> dict:
    """Run ``fn``, expect the ``_fail`` contract (JSON error, exit 1)."""
    buf = io.StringIO()
    with patch.object(sys, "stdout", buf):
        try:
            fn()
        except SystemExit as exc:
            assert exc.code == 1
        else:
            raise AssertionError("expected _fail SystemExit(1)")
    return json.loads(buf.getvalue())


def test_store_stream_artifact_unwraps_envelope_token():
    """Regression: artifact streaming under an envelope token must send
    ``Bearer rt_env123`` (pre-T-209 it sent the raw envelope → 401)."""
    with tempfile.TemporaryDirectory() as tmp:
        tf = _token_file(tmp, '{"token": "rt_env123"}\n')
        with _installed_fake_httpx(200) as seen:
            size = store._stream_artifact(
                "art_1", Path(tmp) / "out.bin", "http://relay:8788", str(tf)
            )
        assert size == 14
        assert (Path(tmp) / "out.bin").read_bytes() == b"hello artifact"
        assert seen["headers"]["Authorization"] == "Bearer rt_env123"
        assert seen["url"] == "http://relay:8788/relay/v2/storage/files/art_1"


def test_store_stream_artifact_plain_token_unchanged():
    with tempfile.TemporaryDirectory() as tmp:
        tf = _token_file(tmp, "rt_plain123\n")
        with _installed_fake_httpx(200) as seen:
            store._stream_artifact(
                "art_1", Path(tmp) / "out.bin", "http://relay:8788", str(tf)
            )
        assert seen["headers"]["Authorization"] == "Bearer rt_plain123"


def test_store_stream_artifact_401_hints_invalid_token_file():
    with tempfile.TemporaryDirectory() as tmp:
        tf = _token_file(tmp, '{"token": "rt_env123"}\n')
        with _installed_fake_httpx(401):
            err = _expect_fail(
                lambda: store._stream_artifact(
                    "art_1", Path(tmp) / "out.bin", "http://relay:8788", str(tf)
                )
            )["error"]
        assert "401 Unauthorized" in err
        assert "may be legacy/plain" in err
        assert "RELAY_TOKEN_FILE" in err


def test_backup_create_stream_artifact_unwraps_envelope_token():
    """Regression: backup_create.py artifact streaming under an envelope
    token must send the unwrapped bearer token."""
    env_backup = dict(os.environ)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["RELAY_BASE_URL"] = "http://relay:8788"
            os.environ["RELAY_TOKEN_FILE"] = str(_token_file(tmp, '{"token": "rt_env123"}'))
            with _installed_fake_httpx(200) as seen:
                size = backup_create._stream_artifact("art_1", Path(tmp) / "out.bin")
            assert size == 14
            assert (Path(tmp) / "out.bin").read_bytes() == b"hello artifact"
            assert seen["headers"]["Authorization"] == "Bearer rt_env123"
    finally:
        os.environ.clear()
        os.environ.update(env_backup)


def test_backup_create_stream_artifact_401_hints_invalid_token_file():
    env_backup = dict(os.environ)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["RELAY_BASE_URL"] = "http://relay:8788"
            os.environ["RELAY_TOKEN_FILE"] = str(_token_file(tmp, "rt_plain123"))
            with _installed_fake_httpx(401):
                err = _expect_fail(
                    lambda: backup_create._stream_artifact("art_1", Path(tmp) / "out.bin")
                )["error"]
            assert "401 Unauthorized" in err
            assert "may be legacy/plain" in err
            assert "RELAY_TOKEN_FILE" in err
    finally:
        os.environ.clear()
        os.environ.update(env_backup)


class _RealEchoHandler(BaseHTTPRequestHandler):
    """Relay-like GET endpoint: echoes back the seen Authorization header."""

    seen: dict = {}
    body = b"real-http-artifact-body"

    def do_GET(self):
        try:
            _RealEchoHandler.seen["auth"] = self.headers.get("Authorization", "")
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(self.body)))
            self.end_headers()
            self.wfile.write(self.body)
        except BrokenPipeError:
            pass

    def log_message(self, format, *args):  # noqa: A002 — http.server's own signature
        pass


def test_real_http_stream_sends_unwrapped_envelope_token():
    """Live-style proof with REAL httpx on a local socket: a relay-like
    server sees ``Authorization: Bearer <bare token>`` — not the envelope —
    when the token file holds ``{"token": ...}`` (reproduces the
    pre-fix 401-praxis finding IOWAP-STORAGE-01, now green)."""
    pytest.importorskip("httpx")
    import httpx  # noqa: F401,PLC0415 — prove the real module is loadable

    server = ThreadingHTTPServer(("127.0.0.1", 0), _RealEchoHandler)
    port = server.server_address[1]
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tf = _token_file(tmp, '{"token": "rt_live_env"}\n')
            size = store._stream_artifact(
                "art_live", Path(tmp) / "out.bin", f"http://127.0.0.1:{port}", str(tf)
            )
            assert size == len(_RealEchoHandler.body)
            assert (Path(tmp) / "out.bin").read_bytes() == _RealEchoHandler.body
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
    assert _RealEchoHandler.seen["auth"] == "Bearer rt_live_env", _RealEchoHandler.seen


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"{len(fns)} token-unwrap tests passed")
