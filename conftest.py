"""pytest bootstrap for the iowap-storage node (T-209).

The handlers are flat scripts inside ``handlers/`` that import each other
by bare module name (``store.py`` → ``_common``) and are normally run as
container entrypoints (README "Quick Start (manual)") — there is no
package to install. Tests therefore get ``handlers/`` on ``sys.path``
here, and the storage base env gets a sandbox default so no test can
accidentally read or write a live ``/storage`` tree
(``_common.STORAGE_PATH`` resolves ``RELAY_STORAGE_PATH`` at import time).

Each test file also runs standalone as a plain script
(``python3 test_token_unwrap.py``), mirroring the legacy
``test_t005d_read_payload.py`` convention.
"""

import os
import sys
import tempfile
from pathlib import Path

_REPO = Path(__file__).resolve().parent
_HANDLERS = _REPO / "handlers"

for _path in (str(_HANDLERS), str(_REPO)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

os.environ.setdefault(
    "RELAY_STORAGE_PATH",
    str(Path(tempfile.gettempdir()) / "iowap-storage-pytest-base"),
)
