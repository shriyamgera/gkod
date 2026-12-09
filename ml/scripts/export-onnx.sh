#!/bin/sh
# Makes the ONNX copy of our model that runs in a visitor's browser (WebGPU): run 1's picked adapter merged into the
# base model (mlx-lm fuse), then exported by onnxruntime-genai's model builder for WebGPU.
#
#   ml/scripts/export-onnx.sh [int8|kqmixed|plain]
#
#   plain    4-bit weights, round-to-nearest, blocks of 32 (about 850 MB)
#   kqmixed  4-bit k-quant, with the output layer and the most sensitive layers in 8-bit (about 1.1 GB)
#   int8     8-bit weights everywhere (about 1.9 GB): the copy the site uses, picked in ml/PICK_RULE.md (9 Dec)
#
# Writes ml/models/gkod-run1-s699-onnx-<variant>/ (git-ignored). Needs the export venv:
#   python3.12 -m venv ml/.venv-onnx && ml/.venv-onnx/bin/python3.12 -m pip install -r ml/requirements-onnx.txt
# Score a copy before the site uses it: ml/scripts/onnx-prompts.py, then e2e/onnx/answer.mjs (see ml/README.md).
set -eu
cd "$(dirname "$0")/../.."
VARIANT="${1:-int8}"
case "$VARIANT" in
  plain) OPTS="-p int4" ;;
  kqmixed) OPTS="-p int4 --extra_options algo_config=k_quant_mixed" ;;
  int8) OPTS="-p int8" ;;
  *) echo "Unknown variant $VARIANT (plain, kqmixed or int8)." >&2; exit 1 ;;
esac
BASE=ml/models/qwen2.5-coder-1.5b-instruct
ADAPTER=adapters/run1-insurance/at/0000699
FUSED=ml/models/gkod-run1-s699-fused
OUT="ml/models/gkod-run1-s699-onnx-$VARIANT"
# Python's XML module needs Homebrew's expat on this Mac (see ml/README.md); python is called directly, not through
# pip's /bin/sh launcher, which drops this variable
DYLD_LIBRARY_PATH="$(brew --prefix expat)/lib"
export DYLD_LIBRARY_PATH
if [ ! -f "$FUSED/model.safetensors" ]; then
  ml/.venv/bin/python -m mlx_lm fuse --model "$BASE" --adapter-path "$ADAPTER" --save-path "$FUSED"
fi
# shellcheck disable=SC2086
ml/.venv-onnx/bin/python3.12 -m onnxruntime_genai.models.builder -i "$FUSED" -o "$OUT" -e webgpu -c ml/models/.onnx-cache $OPTS
shasum -a 256 "$OUT/model.onnx" "$OUT/model.onnx.data"
du -sh "$OUT"
