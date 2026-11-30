"""Paths of the Module C code and runtime data, and the model revisions used for the room."""
import json
from pathlib import Path

# Code: module_c/pipeline/{Integrate,SpatialLM,GALA}. Runtime data (examples/, models/,
# outputs/, .venv*, runtime/) stays in module_c/.
PIPELINE = Path(__file__).resolve().parents[1]
ROOT = PIPELINE.parent
SPATIALLM = PIPELINE / 'SpatialLM'
GALA = PIPELINE / 'GALA'
CASE = ROOT / 'examples/room'
MINICPM_ID = 'openbmb/MiniCPM5-2B'
MINICPM_REVISION = '42433e90dad95123ab87729fd7011e7110629556'
SPATIALLM_ID = 'manycore-research/SpatialLM1.1-Qwen-0.5B'
SPATIALLM_REVISION = 'b3ae9ad7a8689bc130a242c7f922a8cc290c1b59'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def dump(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
