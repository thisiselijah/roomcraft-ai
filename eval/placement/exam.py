"""Which exam: EXAM=instructions (default, results/) or EXAM=instructions2 (results2/)."""
import importlib, os
from pathlib import Path

NAME = os.environ.get("EXAM", "instructions")
EXAM = importlib.import_module(NAME).EXAM
R = Path(__file__).resolve().parent / NAME.replace("instructions", "results")
R.mkdir(exist_ok=True)
