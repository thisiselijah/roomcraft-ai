#!/usr/bin/env bash
# Module C on Linux x86_64 / WSL2 with an NVIDIA GPU.
#
#   bash module_c/setup/setup_linux.sh [--live] [--spatiallm] [--llamacpp] [--skip-blender]
#
#   (always)      .venv with the pipeline and service requirements
#   --live        MiniCPM5-2B through transformers (CUDA BF16)
#   --llamacpp    MiniCPM5-2B GGUF for llama-server instead (any GPU or CPU; needs llama.cpp)
#   --spatiallm   .venv-spatiallm and SpatialLM1.1 for recognizing new rooms (CUDA)
#   Blender 4.5 is downloaded for renders unless --skip-blender.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."  # module_c/
export PYTHONPATH="$PWD/pipeline${PYTHONPATH:+:$PYTHONPATH}"
python=${PYTHON311:-python3.11}
live=0
spatial=0
llamacpp=0
skip_blender=0
for arg in "$@"; do
  case "$arg" in
    --live) live=1 ;;
    --spatiallm) spatial=1 ;;
    --llamacpp) llamacpp=1 ;;
    --skip-blender) skip_blender=1 ;;
    --help|-h)
      sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    *) printf 'Unknown option: %s\n' "$arg" >&2; exit 2 ;;
  esac
done
if [[ $(uname -s) != Linux || $(uname -m) != x86_64 ]]; then
  printf '%s\n' 'Use Linux x86_64 or WSL2 Ubuntu x86_64.' >&2
  exit 2
fi
"$python" -c 'import sys; assert sys.version_info[:2] == (3,11), "Use Python 3.11 via PYTHON311"'
if [[ ! -x .venv/bin/python ]]; then "$python" -m venv .venv; fi
runtime_python=.venv/bin/python
"$runtime_python" -m pip install -r pipeline/requirements.txt -r service/requirements.txt
export PYTHONDONTWRITEBYTECODE=1
unset HF_HUB_OFFLINE TRANSFORMERS_OFFLINE
if (( live )); then
  "$runtime_python" -m pip install 'torch==2.8.0' --index-url https://download.pytorch.org/whl/cu128
  "$runtime_python" -m pip install -r pipeline/requirements-minicpm.txt
  "$runtime_python" -m Integrate.download_models minicpm5
fi
if (( llamacpp )); then
  gguf=models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf
  mkdir -p "$(dirname "$gguf")"
  [[ -f "$gguf" ]] || curl --fail --location --retry 3 --output "$gguf" \
    https://huggingface.co/openbmb/MiniCPM5-2B-GGUF/resolve/main/MiniCPM5-2B-Q8_0.gguf
  command -v llama-server >/dev/null || printf '%s\n' 'llama-server not found: build or install llama.cpp, or set LLAMA_SERVER_BIN.'
fi
if (( spatial )); then
  if [[ ! -x .venv-spatiallm/bin/python ]]; then "$python" -m venv .venv-spatiallm; fi
  spatial_python=.venv-spatiallm/bin/python
  "$spatial_python" -m pip install 'torch==2.8.0' 'torchvision==0.23.0' --index-url https://download.pytorch.org/whl/cu128
  "$spatial_python" -m pip install -r pipeline/requirements-spatiallm.txt
  "$spatial_python" -m pip install --no-index --find-links 'https://data.pyg.org/whl/torch-2.8.0+cu128.html' 'torch-scatter==2.1.2+pt28cu128'
  flash_source=https://github.com/Dao-AILab/flash-attention/releases/download/v2.8.3.post2
  flash_wheel=flash_attn-2.8.3.post2+cu12torch2.8cxx11abiTRUE-cp311-cp311-linux_x86_64.whl
  "$spatial_python" -m pip install "$flash_source/$flash_wheel#sha256=92aabf18ecfcf5d620ac7fe97fafe88f83e714b7a790e4bf219dff4a404cfb38"
  "$spatial_python" -m Integrate.download_models spatiallm
fi

download() {
  local url=$1 dest=$2 expected=$3
  curl --fail --location --retry 3 --output "$dest.part" "$url"
  printf '%s  %s\n' "$expected" "$dest.part" | sha256sum --check --status
  mv "$dest.part" "$dest"
}
if (( ! skip_blender )); then
  binary=${BLENDER_BIN:-"$PWD/runtime/blender-4.5.0-linux-x64/blender"}
  if [[ ! -x "$binary" ]]; then
    if [[ -n ${BLENDER_BIN:-} ]]; then
      printf 'BLENDER_BIN does not exist: %s\n' "$BLENDER_BIN" >&2
      exit 2
    fi
    mkdir -p runtime
    archive=runtime/blender-4.5.0-linux-x64.tar.xz
    download https://download.blender.org/release/Blender4.5/blender-4.5.0-linux-x64.tar.xz "$archive" \
      1188b95cc12321c770b631939f7c25a096910b6f884a990bf9c0f62d52b38aec
    tar -xJf "$archive" -C runtime
    rm "$archive"
  fi
  libdir="$PWD/runtime/lib/usr/lib/x86_64-linux-gnu"
  export LD_LIBRARY_PATH="$libdir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  if ldd "$binary" | grep 'libSM.so.6 => not found'; then
    mkdir -p runtime/lib
    download https://archive.ubuntu.com/ubuntu/pool/main/libs/libsm/libsm6_1.2.3-1build3_amd64.deb runtime/libsm.deb \
      1d27ebc381b499075a28c504be4d7d424c63b6866354736ac7f8d25813860cdf
    dpkg-deb -x runtime/libsm.deb runtime/lib
  fi
  if ldd "$binary" | grep 'libICE.so.6 => not found'; then
    mkdir -p runtime/lib
    download https://archive.ubuntu.com/ubuntu/pool/main/libi/libice/libice6_1.0.10-1build3_amd64.deb runtime/libice.deb \
      ad1edb5303574fee154e487947177e5bd15363aa71b92f78f5a2a7145fdb81c5
    dpkg-deb -x runtime/libice.deb runtime/lib
  fi
  "$binary" --version | sed -n '1p'
fi
"$runtime_python" -m pip check
printf '%s\n' 'Ready. Service: cd module_c/service && ../.venv/bin/python -m uvicorn app:app --port 8110 (MODULE_C_LLM=transformers for --live). CLI: .venv/bin/python pipeline/run.py live --help'
