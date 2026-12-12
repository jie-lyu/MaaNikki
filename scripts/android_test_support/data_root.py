"""The temporary data root of an Android test process (moved from test_android_backend.py, whose import used to set
it for every file that imported it)."""
from __future__ import annotations

import os
import tempfile


def use_temporary_data_root() -> str:
    """Point MAANIKKI_DATA_DIR at a new temporary directory for the rest of this test process, so that whatever an
    Android test writes under the data root (logs/android/, logs/performance/) goes there, never into the checkout or
    the developer's own data directory. Call it before the first import of android.paths (its DATA_ROOT is fixed at
    import). The directory is left in place, as before. Returns its path."""
    os.environ["MAANIKKI_DATA_DIR"] = tempfile.mkdtemp(prefix="maanikki-android-tests-")
    return os.environ["MAANIKKI_DATA_DIR"]
