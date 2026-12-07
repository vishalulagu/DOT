from __future__ import annotations

import site
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
# Drop src/dot from sys.path so stdlib modules like 'platform' are never shadowed.
sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE]

VENV_SITE = ROOT / ".venv" / "Lib" / "site-packages"
if VENV_SITE.is_dir():
    site.addsitedir(str(VENV_SITE))
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dot.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
