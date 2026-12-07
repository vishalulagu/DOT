import site
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VENV_SITE = ROOT / ".venv" / "Lib" / "site-packages"
if sys.prefix == sys.base_prefix and VENV_SITE.is_dir():
    site.addsitedir(str(VENV_SITE))
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from send2trash import send2trash  # type: ignore[import-untyped]

from dot.security.permissions import local_path

if __name__ == "__main__":
    path = local_path(sys.argv[1])
    info = path.stat()
    if (
        not path.is_file()
        or info.st_nlink != 1
        or (info.st_ino, info.st_mtime_ns) != (int(sys.argv[2]), int(sys.argv[3]))
    ):
        raise SystemExit(1)
    send2trash(str(path))
