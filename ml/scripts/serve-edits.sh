#!/bin/sh
# Starts the classic model's server for the API's /make: typed edits ("make it 10 mm wider") with no language model, on
# this Mac (not in Docker), listening on 127.0.0.1 only.
#
#   ml/scripts/serve-edits.sh [MODEL_DIR] [PORT]
#
# Default: data/ml/ml4 on port 8091 (train it with `python -m tree train --out ../data/ml/ml4 --fill nearest --edits`).
# Then start the API with GKOD_EDITS_URL=http://127.0.0.1:8091 (from Docker: http://host.docker.internal:8091). Without
# it, or when this server has no answer, the API asks the language model, as before.
set -e
cd "$(dirname "$0")/../.."
MODEL="$(cd "${1:-data/ml/ml4}" && pwd)"
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib"
export DYLD_LIBRARY_PATH
cd ml
exec .venv/bin/python -m tree.serve --model "$MODEL" --port "${2:-8091}"
