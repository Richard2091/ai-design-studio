"""cadkit 命令行入口：python scripts/cadkit_cli.py <子命令> ...（用法见 cadkit/__main__.py 或 --help）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cadkit.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
