#!/usr/bin/env bash
# Start the RoomCraft services for local development, wait until each is
# healthy, and stop them all on Ctrl+C (or when any of them exits).
#
#   scripts/dev.sh                       # everything
#   scripts/dev.sh web module-b          # only some: llama, module-c, module-b, module-a, web
#   scripts/dev.sh --device mps          # torch device for Module B's SF3D route:
#                                        #   cuda | mps | cpu | auto (default; MODULE_B_DEVICE)
#   scripts/dev.sh --prod                # serve web-ui from a production build (next build + start)
#
#   llama     llama-server with MiniCPM5 (GGUF)   :8090  (LLAMA_PORT)
#   chat      llama-server with a larger model to    :8091  (CHAT_PORT)   only if CHAT_MODEL exists
#             talk with (Qwen3.5-9B); starts with llama; CHAT_MODEL= turns it off
#   module-c  Module C placement service          :8110  (MODULE_C_PORT)  needs llama
#   module-b  Module B furniture service          :8100  (MODULE_B_PORT)
#   module-a  Module A room reconstruction        :8120  (MODULE_A_PORT)  CUDA GPU
#   web       web-ui (next dev, or start)         :3123  (WEB_PORT)
#
# Only web listens on every interface; the services listen on 127.0.0.1 and
# are reached through web-ui's /api/module-*/ proxies.
#
# ROOMCRAFT_KEEP_DATA=1 makes Module C keep uploaded rooms and jobs on disk, for testing.
#
# Logs go to .logs/<service>.log (LOG_DIR to change; a second stack on other
# ports should use its own). Works with macOS's bash 3.2.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR=${LOG_DIR:-$ROOT/.logs}
LLAMA_PORT=${LLAMA_PORT:-8090}
MODULE_C_PORT=${MODULE_C_PORT:-8110}
MODULE_B_PORT=${MODULE_B_PORT:-8100}
MODULE_A_PORT=${MODULE_A_PORT:-8120}
WEB_PORT=${WEB_PORT:-3123}
LLAMA_MODEL=${LLAMA_MODEL:-$ROOT/module_c/models/minicpm5-gguf/MiniCPM5-2B-Q8_0.gguf}
CHAT_PORT=${CHAT_PORT:-8091}
CHAT_MODEL=${CHAT_MODEL-$ROOT/module_c/models/chat/Qwen3.5-9B-Q4_K_M.gguf}
HEALTH_TIMEOUT=${HEALTH_TIMEOUT:-120}
# Module A's interpreter (torch + VGGT); module_a/setup/setup_linux.sh creates the default.
MODULE_A_PYTHON=${MODULE_A_PYTHON:-$ROOT/module_a/.venv/bin/python}

MODULE_B_DEVICE=${MODULE_B_DEVICE:-auto}
PROD=0

ALL="llama module-c module-b module-a web"
SERVICES=""
while (( $# )); do
  case "$1" in
    --device) [[ $# -ge 2 ]] || { echo "--device needs a value: cuda, mps, cpu or auto" >&2; exit 2; }
              MODULE_B_DEVICE=$2; shift 2 ;;
    --device=*) MODULE_B_DEVICE=${1#--device=}; shift ;;
    --prod) PROD=1; shift ;;
    -h|--help) awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0 ;;
    -*) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
    *) case " $ALL " in *" $1 "*) SERVICES="$SERVICES $1" ;;
         *) echo "Unknown service: $1 (choose from: $ALL)" >&2; exit 2 ;; esac
       shift ;;
  esac
done
case "$MODULE_B_DEVICE" in cuda|mps|cpu|auto) ;;
  *) echo "Unknown device: $MODULE_B_DEVICE (choose from: cuda, mps, cpu, auto)" >&2; exit 2 ;; esac
if [[ -n "$SERVICES" ]]; then WANT="$SERVICES "; else WANT=" $ALL "; fi
wants() { [[ "$WANT" == *" $1 "* ]]; }

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
fail() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

# --- Preflight -------------------------------------------------------------------

need_port() {
  if lsof -nP -iTCP:"$1" -sTCP:LISTEN -t >/dev/null 2>&1; then
    fail "port $1 ($2) is already in use; stop that process or set ${3}=<port>"
  fi
}

if wants llama; then
  command -v "${LLAMA_SERVER_BIN:-llama-server}" >/dev/null ||
    fail "llama-server not found (macOS: brew install llama.cpp, or set LLAMA_SERVER_BIN)"
  [[ -f "$LLAMA_MODEL" ]] || fail "model not found: $LLAMA_MODEL
  download: curl -fL -o '$LLAMA_MODEL' https://huggingface.co/openbmb/MiniCPM5-2B-GGUF/resolve/main/MiniCPM5-2B-Q8_0.gguf"
  need_port "$LLAMA_PORT" llama LLAMA_PORT
  [[ -f "$CHAT_MODEL" ]] && need_port "$CHAT_PORT" chat CHAT_PORT
fi
if wants module-c; then
  [[ -x "$ROOT/module_c/.venv/bin/python" ]] ||
    fail "module_c/.venv missing: bash module_c/setup/setup_mac.sh (macOS) or setup_linux.sh (Linux)"
  "$ROOT/module_c/.venv/bin/python" -c 'import fastapi, uvicorn' 2>/dev/null ||
    fail "module_c/.venv lacks the service packages: uv pip install --python module_c/.venv/bin/python -r module_c/service/requirements.txt"
  need_port "$MODULE_C_PORT" module-c MODULE_C_PORT
fi
if wants module-b; then
  command -v uv >/dev/null || fail "uv not found (brew install uv)"
  if [[ "$MODULE_B_DEVICE" == cuda ]] && ! command -v nvidia-smi >/dev/null; then
    printf '\033[33mwarning:\033[0m --device cuda but no nvidia-smi; SF3D jobs will be refused\n' >&2
  fi
  need_port "$MODULE_B_PORT" module-b MODULE_B_PORT
fi
if wants module-a; then
  [[ -x "$MODULE_A_PYTHON" ]] || fail "module_a/.venv missing: bash module_a/setup/setup_linux.sh (or set MODULE_A_PYTHON)"
  "$MODULE_A_PYTHON" -c 'import fastapi, uvicorn, torch' 2>/dev/null ||
    fail "$MODULE_A_PYTHON lacks torch or the service packages: bash module_a/setup/setup_linux.sh"
  need_port "$MODULE_A_PORT" module-a MODULE_A_PORT
fi
if wants web; then
  [[ -d "$ROOT/web-ui/node_modules" ]] || fail "web-ui/node_modules missing: (cd web-ui && npm install)"
  need_port "$WEB_PORT" web WEB_PORT
fi

# --- Process management ------------------------------------------------------------

mkdir -p "$LOG_DIR"
set -m  # each background job gets its own process group, so its children stop with it
NAMES=()
PIDS=()

cleanup() {
  trap - EXIT INT TERM HUP
  if (( ${#PIDS[@]} )); then
    echo
    bold "Stopping services…"
    for pid in "${PIDS[@]}"; do kill -TERM -- "-$pid" 2>/dev/null || true; done
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      alive=0
      for pid in "${PIDS[@]}"; do kill -0 "$pid" 2>/dev/null && alive=1; done
      (( alive )) || break
      sleep 0.5
    done
    for pid in "${PIDS[@]}"; do kill -KILL -- "-$pid" 2>/dev/null || true; done
  fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
trap 'exit 129' HUP  # terminal closed

# start <name> <dir> <command…>: run in the background, logging to .logs/<name>.log
start() {
  local name=$1 dir=$2
  shift 2
  (cd "$dir" && exec "$@") >"$LOG_DIR/$name.log" 2>&1 &
  NAMES+=("$name")
  PIDS+=("$!")
  disown "$!"  # no "Terminated" job notices on shutdown; we track the PID ourselves
}

pid_of() {
  local i
  for i in "${!NAMES[@]}"; do [[ "${NAMES[$i]}" == "$1" ]] && echo "${PIDS[$i]}"; done
}

# wait_healthy <name> <url>: until the URL answers 2xx, the process dies, or timeout.
wait_healthy() {
  local name=$1 url=$2 pid deadline
  pid=$(pid_of "$name")
  deadline=$((SECONDS + HEALTH_TIMEOUT))
  printf '  %-9s starting' "$name"
  until curl -sf -o /dev/null --max-time 2 "$url"; do
    if ! kill -0 "$pid" 2>/dev/null; then
      printf '\r  %-9s \033[31mexited\033[0m — last lines of .logs/%s.log:\n' "$name" "$name"
      tail -n 15 "$LOG_DIR/$name.log" >&2
      exit 1
    fi
    (( SECONDS < deadline )) || { printf '\n'; fail "$name not healthy after ${HEALTH_TIMEOUT}s; see .logs/$name.log"; }
    printf '.'
    sleep 1
  done
  printf '\r  %-9s \033[32mready\033[0m  %s\033[K\n' "$name" "${url%/*}"
}

# --- Start ----------------------------------------------------------------------------

bold "Starting:$WANT"
if wants llama; then
  start llama "$ROOT/module_c" env MODEL="$LLAMA_MODEL" PORT="$LLAMA_PORT" bash setup/start_llama_server.sh
  wait_healthy llama "http://127.0.0.1:$LLAMA_PORT/health"
  if [[ -f "$CHAT_MODEL" ]]; then
    # Router mode, so that jobs needing the GPU can unload it (service/gpu_lock.py).
    # cache-ram: by default it keeps up to 8 GB of past prompts in main memory.
    printf '[chat]\nmodel = %s\nctx-size = 8192\nparallel = 1\nn-gpu-layers = 999\njinja = true\nload-on-startup = true\ncache-ram = 0\n' \
      "$CHAT_MODEL" >"$LOG_DIR/chat.ini"
    start chat "$ROOT/module_c" "${LLAMA_SERVER_BIN:-llama-server}" --models-preset "$LOG_DIR/chat.ini" --models-max 1 \
      --host 127.0.0.1 --port "$CHAT_PORT" --no-ui
    wait_healthy chat "http://127.0.0.1:$CHAT_PORT/health"
    export CHAT_SERVER_URL="http://127.0.0.1:$CHAT_PORT"
  fi
fi
if wants module-c; then
  start module-c "$ROOT/module_c/service" env LLAMA_SERVER_URL="http://127.0.0.1:$LLAMA_PORT" \
    ../.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port "$MODULE_C_PORT"
  wait_healthy module-c "http://127.0.0.1:$MODULE_C_PORT/rooms"
fi
if wants module-b; then
  start module-b "$ROOT/module_b/service" env MODULE_B_DEVICE="$MODULE_B_DEVICE" \
    uv run uvicorn app:app --host 127.0.0.1 --port "$MODULE_B_PORT"
  wait_healthy module-b "http://127.0.0.1:$MODULE_B_PORT/health"
  # Report the resolved device and whether SF3D can run with it.
  curl -s "http://127.0.0.1:$MODULE_B_PORT/templates" | python3 -c '
import json, sys
s = json.load(sys.stdin)["sf3d"]
print("            SF3D device: %s, %s" % (s["device"], "available" if s["available"] else "unavailable: " + s["reason"]))
' || true
fi
if wants module-a; then
  start module-a "$ROOT/module_a/service" \
    "$MODULE_A_PYTHON" -m uvicorn app:app --host 127.0.0.1 --port "$MODULE_A_PORT"
  wait_healthy module-a "http://127.0.0.1:$MODULE_A_PORT/health"
fi
if wants web; then
  # Point web-ui at the services started here; otherwise leave MODULE_*_URL to the
  # environment or web-ui/.env.local (e.g. Module C on another machine over Tailscale).
  urls=()
  wants module-b && urls+=("MODULE_B_URL=http://127.0.0.1:$MODULE_B_PORT")
  wants module-c && urls+=("MODULE_C_URL=http://127.0.0.1:$MODULE_C_PORT")
  wants module-a && urls+=("MODULE_A_URL=http://127.0.0.1:$MODULE_A_PORT")
  if (( PROD )); then
    bold "Building web-ui…"
    rm -rf "$ROOT/web-ui/.next/cache"  # Turbopack's cache can keep serving old CSS after globals.css changes
    (cd "$ROOT/web-ui" && npx next build) >"$LOG_DIR/web-build.log" 2>&1 ||
      { tail -n 20 "$LOG_DIR/web-build.log" >&2; fail "next build failed; see .logs/web-build.log"; }
    start web "$ROOT/web-ui" env ${urls[@]+"${urls[@]}"} npx next start -p "$WEB_PORT"
  else
    start web "$ROOT/web-ui" env ${urls[@]+"${urls[@]}"} npx next dev -p "$WEB_PORT"
  fi
  wait_healthy web "http://127.0.0.1:$WEB_PORT/"
fi

echo
if [[ "${ROOMCRAFT_KEEP_DATA:-}" == 1 ]]; then
  printf '\033[33mwarning:\033[0m ROOMCRAFT_KEEP_DATA=1: Module C keeps uploaded rooms and instructions (testing only)\n'
fi
bold "All up. Logs: .logs/<service>.log  ·  Ctrl+C stops everything."
wants web && echo "  Open http://localhost:$WEB_PORT"

# Exit (and stop the rest) as soon as any service stops on its own.
while :; do
  for i in "${!NAMES[@]}"; do
    if ! kill -0 "${PIDS[$i]}" 2>/dev/null; then
      printf '\n\033[31m%s exited\033[0m — last lines of .logs/%s.log:\n' "${NAMES[$i]}" "${NAMES[$i]}" >&2
      tail -n 15 "$LOG_DIR/${NAMES[$i]}.log" >&2
      exit 1
    fi
  done
  sleep 2
done
