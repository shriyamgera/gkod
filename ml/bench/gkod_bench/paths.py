"""Where things are in the repository."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
GKOD_BIN = REPO / "tools" / "bin" / "gkod.mjs"
SETS = REPO / "data" / "sets" / "v1"
SETS_HASHES = REPO / "datagen" / "sets-v1.sha256"
# the real-world test set (gkod_bench/realset.py): data/sets/real-1/test.jsonl, frozen in datagen/real-1.sha256
REAL_SETS = REPO / "data" / "sets"
REAL_HASHES = REPO / "datagen" / "real-1.sha256"
# practice requests for the self-check round (datagen `sets practice`): training material, not a benchmark split
PRACTICE_SETS = REPO / "data" / "sets" / "v1-practice"
PRACTICE_HASHES = REPO / "datagen" / "sets-v1-practice.sha256"
# practice edits (datagen `sets edits`): edits of the practice parts, to measure an edit round without a dev look
EDIT_SETS = REPO / "data" / "sets" / "v1-edits"
EDIT_HASHES = REPO / "datagen" / "sets-v1-edits.sha256"
RESULTS = REPO / "results"
ENV_FILE = REPO / ".env"
MCP_PYTHON = REPO / "mcp" / ".venv" / "bin" / "python"
LOCAL_MODEL = REPO / "ml" / "models" / "qwen2.5-coder-1.5b-instruct"
# fixed dev subsets (lists of prompt ids), for learning curves
SUBSETS = REPO / "ml" / "bench" / "subsets"
