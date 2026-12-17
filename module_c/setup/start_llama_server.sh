#!/usr/bin/env bash
# Serve MiniCPM5-2B (GGUF) with llama.cpp for `run.py live --llm llamacpp`.
#
#   bash module_c/setup/start_llama_server.sh            # models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf on :8090
#   MODEL=/path/to/model.gguf PORT=8091 bash module_c/setup/start_llama_server.sh
#
# Needs llama.cpp's llama-server on PATH (macOS: brew install llama.cpp) or LLAMA_SERVER_BIN.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
model=${MODEL:-models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf}
port=${PORT:-8090}
bin=${LLAMA_SERVER_BIN:-llama-server}
if [[ ! -f "$model" ]]; then
  printf 'Model not found: %s\nDownload it with:\n  curl -fL -o %s https://huggingface.co/openbmb/MiniCPM5-2B-GGUF/resolve/main/MiniCPM5-2B-Q8_0.gguf\n' "$model" "$model" >&2
  exit 2
fi
# One slot keeps greedy decoding deterministic; --jinja uses the GGUF's own
# chat template, which honors enable_thinking=false.
# --cache-ram 0: by default it keeps up to 8 GB of past prompts in main memory.
exec "$bin" -m "$model" --host 127.0.0.1 --port "$port" \
  --ctx-size 8192 --parallel 1 --n-gpu-layers 999 --jinja --no-ui --cache-ram 0
