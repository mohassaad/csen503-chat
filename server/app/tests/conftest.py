# Put the repository root on sys.path so `from server.app import ...` works with plain `pytest`.
import pathlib
import sys

ROOT = str(pathlib.Path(__file__).resolve().parents[3])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
