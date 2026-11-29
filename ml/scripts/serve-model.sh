#!/bin/sh
# Starts our model's server for the API's /make: mlx-lm's HTTP server on this Mac (not in Docker), with the base
# model and a LoRA adapter, listening on 127.0.0.1 only.
#
#   ml/scripts/serve-model.sh [ADAPTER_DIR] [PORT]
#
# Default: run 1's picked checkpoint (adapters/run1-insurance/at/0000699, see ml/PICK_RULE.md) on port 8090. Then
# start the API with GKOD_MODEL_URL=http://127.0.0.1:8090 (from Docker: http://host.docker.internal:8090) and
# GKOD_MODEL_LABEL set to the adapter's name, so each answer says which model wrote it.
#
# --allowed-origins none: mlx-lm lets every web page read its answers by default (CORS *). Only the API calls it,
# server to server, so no page may.
set -eu
cd "$(dirname "$0")/../.."
ADAPTER="${1:-adapters/run1-insurance/at/0000699}"
PORT="${2:-8090}"
if [ ! -f "$ADAPTER/adapters.safetensors" ] || [ ! -f "$ADAPTER/adapter_config.json" ]; then
  echo "No adapter at $ADAPTER (it needs adapters.safetensors and adapter_config.json)." >&2
  exit 1
fi
echo "adapter $ADAPTER sha256 $(shasum -a 256 "$ADAPTER/adapters.safetensors" | cut -d' ' -f1)"
# Python's XML module needs Homebrew's expat on this Mac (see ml/README.md)
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib"
export DYLD_LIBRARY_PATH
exec ml/.venv/bin/python -m mlx_lm.server \
  --model ml/models/qwen2.5-coder-1.5b-instruct \
  --adapter-path "$ADAPTER" \
  --host 127.0.0.1 --port "$PORT" \
  --max-tokens 1024 \
  --allowed-origins none
