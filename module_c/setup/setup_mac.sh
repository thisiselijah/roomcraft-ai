#!/usr/bin/env bash
# Module C on macOS (Apple Silicon or Intel): placement with MiniCPM5 through
# llama.cpp. SpatialLM (new rooms without a layout) needs Linux + CUDA; rooms
# with a SpatialLM layout.txt work here.
#
#   bash module_c/setup/setup_mac.sh
#
# Needs uv (brew install uv) and llama.cpp (brew install llama.cpp). Downloads
# MiniCPM5-2B Q8_0 GGUF (2.7 GB) once. Blender renders are optional:
# brew install --cask blender, then MODULE_C_BLENDER=/Applications/Blender.app/Contents/MacOS/Blender
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."  # module_c/
[[ $(uname -s) == Darwin ]] || { echo "This script is for macOS; use setup/setup_linux.sh on Linux." >&2; exit 2; }
command -v uv >/dev/null || { echo "uv not found: brew install uv" >&2; exit 2; }
command -v llama-server >/dev/null || echo "warning: llama-server not found (brew install llama.cpp)" >&2

[[ -x .venv/bin/python ]] || uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python -r pipeline/requirements.txt -r service/requirements.txt

gguf=models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf
mkdir -p "$(dirname "$gguf")"
if [[ ! -f "$gguf" ]]; then
  curl --fail --location --retry 3 --output "$gguf.part" \
    https://huggingface.co/openbmb/MiniCPM5-2B-GGUF/resolve/main/MiniCPM5-2B-Q8_0.gguf
  mv "$gguf.part" "$gguf"
fi
echo "Ready. bash module_c/setup/start_llama_server.sh, then cd module_c/service && ../.venv/bin/python -m uvicorn app:app --port 8110"
