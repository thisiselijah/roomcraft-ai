#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"  # module_b/
sf3d_dir="$project_dir/third_party/stable-fast-3d"
venv_dir="$project_dir/.venv-sf3d"

if [[ ! -d "$sf3d_dir/.git" ]]; then
  mkdir -p "$project_dir/third_party"
  git clone https://github.com/Stability-AI/stable-fast-3d.git "$sf3d_dir"
fi

python3 -m venv "$venv_dir"
"$venv_dir/bin/python" -m pip install --upgrade pip setuptools wheel
"$venv_dir/bin/python" -m pip install torch torchvision
pushd "$sf3d_dir" >/dev/null
# The official texture_baker and uv_unwrapper setup.py import torch while
# determining build settings, so they must see torch from this environment.
compat_requirements="$(mktemp)"
trap 'rm -f "$compat_requirements"' EXIT
# gpytoolbox 0.2.0 has no Python 3.12 wheel and its source archive is missing
# CMakeLists.txt. 0.3.8 retains the SF3D-used subdivide/decimate/remesh APIs.
sed 's/^gpytoolbox==0\.2\.0$/gpytoolbox==0.3.8/' requirements.txt > "$compat_requirements"
"$venv_dir/bin/python" -m pip install --no-cache-dir --no-build-isolation -r "$compat_requirements"
rm -f "$compat_requirements"
trap - EXIT

# PyTorch's CUDA runtime wheels can run inference without a system CUDA
# toolkit, but texture_baker also needs nvcc at build time.  The RTX 50-series
# machine used by this project reports SM 12.0 and the current PyTorch wheel is
# CUDA 13.2.  Keep every compiler component on 13.2.86; mixing a newer NVVM
# with the 13.2 ptxas produces an unsupported PTX version.
torch_cuda="$($venv_dir/bin/python -c 'import torch; print(torch.version.cuda or "")')"
if [[ "$torch_cuda" == "13.2" ]]; then
  "$venv_dir/bin/python" -m pip install \
    ninja \
    nvidia-cuda-nvcc==13.2.86 \
    nvidia-nvvm==13.2.86 \
    nvidia-cuda-crt==13.2.86
  cuda_root="$($venv_dir/bin/python -c 'import site; from pathlib import Path; print(next(Path(p) / "nvidia" / "cu13" for p in site.getsitepackages() if (Path(p) / "nvidia" / "cu13").is_dir()))')"
  cuda_arch="$($venv_dir/bin/python -c 'import torch; major, minor = torch.cuda.get_device_capability(); print(f"{major}.{minor}")')"
  pushd "$sf3d_dir/texture_baker" >/dev/null
  CUDA_HOME="$cuda_root" USE_CUDA=1 TORCH_CUDA_ARCH_LIST="$cuda_arch" \
    "$venv_dir/bin/python" setup.py clean --all
  CUDA_HOME="$cuda_root" USE_CUDA=1 TORCH_CUDA_ARCH_LIST="$cuda_arch" \
    "$venv_dir/bin/python" -m pip install \
      --force-reinstall --no-build-isolation --no-cache-dir .
  popd >/dev/null
else
  echo "WARNING: texture_baker CUDA rebuild is configured for CUDA 13.2; detected: $torch_cuda"
fi
popd >/dev/null
"$venv_dir/bin/python" -m pip install -r "$project_dir/pipeline/requirements.txt"

echo
echo "Stable Fast 3D environment is ready."
echo "Accept the gated model license, then authenticate:"
echo "  https://huggingface.co/stabilityai/stable-fast-3d"
echo "  $venv_dir/bin/huggingface-cli login"
