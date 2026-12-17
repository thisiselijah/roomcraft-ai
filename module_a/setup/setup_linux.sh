#!/usr/bin/env bash
# Module A on Linux x86_64 / WSL2 with an NVIDIA GPU.
#
#   bash module_a/setup/setup_linux.sh
#
#   .venv with torch (CUDA), the pipeline and the service requirements, then VGGT-1B's weights
#   (~5 GB) in torch's hub cache. TORCH_INDEX picks the CUDA wheels (default cu128).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."  # module_a/
python=${PYTHON:-python3}
index=${TORCH_INDEX:-https://download.pytorch.org/whl/cu128}
if [[ ! -x .venv/bin/python ]]; then "$python" -m venv .venv; fi
.venv/bin/python -m pip install torch torchvision --index-url "$index"
.venv/bin/python -m pip install -r pipeline/requirements.txt -r service/requirements.txt pytest httpx
PYTHONPATH=pipeline .venv/bin/python -c "from room_recon import run_vggt; run_vggt.ensure_weights()" \
  && echo "VGGT weights ready"
