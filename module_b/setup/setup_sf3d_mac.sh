#!/usr/bin/env bash
# Install Stable Fast 3D for Apple Silicon (MPS, experimental upstream) or CPU.
# The Linux + CUDA counterpart is setup/setup_sf3d.sh.
#
#   bash module_b/setup/setup_sf3d_mac.sh
#
# Also installs the multi-object route (ultralytics + YOLO11 segmentation weights).
# Needs: uv (or python3.11), Homebrew libomp (brew install libomp), git, and a
# Hugging Face login with access to stabilityai/stable-fast-3d (hf auth login);
# the 4 GB weights download on the first run.
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # module_b/
sf3d_dir="$project_dir/third_party/stable-fast-3d"
venv_dir="$project_dir/.venv-sf3d"
python="$venv_dir/bin/python"

[[ $(uname -s) == Darwin ]] || { echo "This script is for macOS; use setup_sf3d.sh on Linux." >&2; exit 2; }
omp="$(brew --prefix libomp 2>/dev/null || true)"
[[ -f "$omp/include/omp.h" ]] || { echo "OpenMP runtime missing: brew install libomp" >&2; exit 2; }

if [[ ! -d "$sf3d_dir/.git" ]]; then
  mkdir -p "$project_dir/third_party"
  git clone --depth 1 https://github.com/Stability-AI/stable-fast-3d.git "$sf3d_dir"
fi

if command -v uv >/dev/null; then
  [[ -x "$python" ]] || uv venv --python 3.11 "$venv_dir"
  pip=(uv pip install --python "$python")
else
  [[ -x "$python" ]] || python3.11 -m venv "$venv_dir"
  "$python" -m pip install --upgrade pip
  pip=("$python" -m pip install)
fi

# The extensions' setup.py import torch, so build them against this venv.
"${pip[@]}" torch torchvision "setuptools==69.5.1" wheel
# Module B's converter (convert_mesh_to_pointcloud.py) runs in this venv too.
"${pip[@]}" Pillow plyfile

# uv_unwrapper builds with clang -fopenmp and links libomp.
export CPPFLAGS="-I$omp/include ${CPPFLAGS:-}"
export CFLAGS="-I$omp/include ${CFLAGS:-}"
export LDFLAGS="-L$omp/lib -Wl,-rpath,$omp/lib ${LDFLAGS:-}"
cd "$sf3d_dir"
"${pip[@]}" --no-build-isolation -r requirements.txt

# Multi-object route (multi_object_image_to_pointcloud.py): YOLO11 instance
# segmentation. The weights go to module_b/models/ (git-ignored).
"${pip[@]}" "ultralytics>=8.3,<9"
mkdir -p "$project_dir/models"
if [[ ! -f "$project_dir/models/yolo11s-seg.pt" ]]; then
  (cd "$project_dir/models" && "$python" -c 'from ultralytics import YOLO; YOLO("yolo11s-seg.pt")')
fi

"$python" - <<'EOF'
import torch
import texture_baker, uv_unwrapper  # noqa: F401  (compiled extensions)
print(f"torch {torch.__version__}, mps available: {torch.backends.mps.is_available()}")
EOF
echo "SF3D ready. Run the Module B service with: scripts/dev.sh --device mps"
