"""The distinct (furniture, relation, reference) tasks of both exams, with whether any spot exists."""
import json
from pathlib import Path
import instructions, instructions2

HERE = Path(__file__).resolve().parent
TASKS = {}  # (asset, relation, reference) -> doable
for module, folder in ((instructions, "results"), (instructions2, "results2")):
    doable = json.loads((HERE / folder / "feasible.json").read_text())
    for text, assets, relation, refs in module.EXAM:
        if len(assets) == len(refs) == 1:
            TASKS[assets[0], relation, refs[0]] = bool(doable[text])
