#!/usr/bin/env bash
# Download missing model weights into the /app/models volume, then serve.
set -euo pipefail
cd /app
backend=${MODULE_C_LLM:-transformers}

if [[ "$backend" == transformers && ! -f models/minicpm5/config.json ]]; then
  echo "Downloading MiniCPM5-2B (about 5 GB) into the models volume…"
  /app/.venv/bin/python -m Integrate.download_models minicpm5
fi
if [[ "$backend" == llamacpp && ! -f models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf ]]; then
  echo "Downloading MiniCPM5-2B Q8_0 GGUF (2.7 GB) into the models volume…"
  mkdir -p models/minicpm5-gguf
  curl -fL --retry 3 -o models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf.part \
    https://huggingface.co/openbmb/MiniCPM5-2B-GGUF/resolve/main/MiniCPM5-2B-Q8_0.gguf
  mv models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf.part models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf
fi
if [[ -x .venv-spatiallm/bin/python && ! -f models/spatiallm/config.json ]]; then
  echo "Downloading SpatialLM1.1 into the models volume…"
  .venv-spatiallm/bin/python -m Integrate.download_models spatiallm
fi

# Tailscale serve is the only way in: listen on the shared loopback by default.
exec /app/.venv/bin/python -m uvicorn app:app --app-dir /app/service \
  --host "${MODULE_C_HOST:-127.0.0.1}" --port "${MODULE_C_PORT:-8110}"
