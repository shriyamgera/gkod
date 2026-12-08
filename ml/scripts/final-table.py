"""The final test's tables, from the saved summaries and records (ml/README.md, "The final test").

Prints two markdown tables: the test split (400 prompts) with each row's full-dev number beside it and a paired test
against the final model, and the real-world set real-1 (200 parts). A row not finished yet is shown as "running".

    ml/.venv/bin/python ml/scripts/final-table.py
"""

from __future__ import annotations

import json
import sys
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml" / "bench"))
from gkod_bench.compare import BOOLEAN as VERDICTS  # noqa: E402  (the harness's own verdicts, the ones compare uses)
RESULTS = ROOT / "results"
FINAL = "run1-insurance-s0000699"

# label, test/real row suffix, full dev row
ROWS = [
    ("**Run 1, step 699 (the final model)**", FINAL, "full-dev-run1-insurance-s0000699"),
    ("Untrained, 0-shot", "untrained-0shot", "local-qwen2.5-coder-1.5b-instruct-0shot"),
    ("Untrained, 3 examples", "untrained-3shot", "local-qwen2.5-coder-1.5b-instruct-3shot"),
    ("Untrained, 3 examples + 3 found by search", "untrained-3shot-rag3", "local-qwen2.5-coder-1.5b-instruct-3shot-rag3"),
    ("Run 1, 3 examples + 3 found by search", "run1-s699-3shot-rag3", "full-dev-run1-insurance-s0000699-3shot-rag3"),
    ("Classic model ML-3 (no language model)", "ml3", "full-dev-ml3"),
    ("Hybrid 1: run 1 + ML-3", "hybrid-run1-ml3", "full-dev-hybrid-run1-ml3"),
    ("Hybrid 2: run 1 + ML-4", "hybrid2-run1-ml4", "full-dev-hybrid2-run1-ml4"),
]


def summary(row: str, split: str) -> dict | None:
    path = RESULTS / row / split / "summary.json"
    if not path.exists():
        return None
    s = json.loads(path.read_text())
    return s if s.get("complete") else None


def right_by_id(row: str, split: str, score: str = "right_part") -> dict[str, bool]:
    out = {}
    for p in (RESULTS / "raw" / row / split).glob("*.json"):
        if p.name == "summary.json" or p.name.startswith("."):
            continue
        r = json.loads(p.read_text())
        out[p.stem] = bool(VERDICTS[score](r.get("scores") or {}))
    return out


def mcnemar(a: dict[str, bool], b: dict[str, bool]) -> tuple[int, int, float]:
    """Only A, only B, and the exact two-sided McNemar p (a binomial test on the prompts where they differ)."""
    ids = a.keys() & b.keys()
    oa = sum(a[i] and not b[i] for i in ids)
    ob = sum(b[i] and not a[i] for i in ids)
    n, k = oa + ob, min(oa, ob)
    p = min(1.0, 2 * sum(comb(n, j) for j in range(k + 1)) / 2**n) if n else 1.0
    return oa, ob, p


def pct(m: dict | None) -> str:
    return f"{100 * m['rate']:.1f}%" if m and m.get("n") else "n/a"


def count(s: dict, tier: str) -> str:
    t = s["tiers"].get(tier)
    return str(t["right_part"]["k"]) if t else "n/a"


def p_text(p: float) -> str:
    return f"{p:.3f}" if p >= 0.001 else f"{p:.0e}"


def test_table() -> str:
    lines = [
        "| Test split (400: 300 new parts, 100 edits) | Exactly right, dev | **Exactly right, test** | New parts right (300) | Edits right (100) | Ready to print | Compiles | Against run 1 on test: only this row, only run 1, McNemar p |",
        "|---|---|---|---|---|---|---|---|",
    ]
    final = right_by_id(f"test-{FINAL}", "test")
    for label, name, dev in ROWS:
        s, d = summary(f"test-{name}", "test"), summary(dev, "dev")
        dev_txt = pct(d["overall"]["right_part"]) if d else "n/a"
        if s is None:
            lines.append(f"| {label} | {dev_txt} | running | | | | | |")
            continue
        o = s["overall"]
        creates = sum(s["tiers"][t]["right_part"]["k"] for t in ("t1", "t2", "t3") if t in s["tiers"])
        if name == FINAL:
            vs = "the final model"
        else:
            oa, ob, p = mcnemar(right_by_id(f"test-{name}", "test"), final)
            vs = f"{oa}, {ob}, p {p_text(p)}"
        lines.append(f"| {label} | {dev_txt} | **{pct(o['right_part'])}** | {creates} | {count(s, 'edit')} | "
                     f"{pct(o['printable_part'])} | {pct(o['compiles'])} | {vs} |")
    return "\n".join(lines)


def real_table() -> str:
    lines = [
        "| Real-world set real-1 (200 Thingiverse Customizer parts) | **Ready to print** | Compiles | Print checks | Shape overlap, mean | Exactly right | Ready to print against run 1: only this row, only run 1, McNemar p |",
        "|---|---|---|---|---|---|---|",
    ]
    final = right_by_id(f"real-{FINAL}", "real", "printable_part")
    for label, name, _ in ROWS:
        s = summary(f"real-{name}", "real")
        if s is None:
            lines.append(f"| {label} | running | | | | | |")
            continue
        o = s["overall"]
        if name == FINAL:
            vs = "the final model"
        else:
            oa, ob, p = mcnemar(right_by_id(f"real-{name}", "real", "printable_part"), final)
            vs = f"{oa}, {ob}, p {p_text(p)}"
        lines.append(f"| {label} | **{pct(o['printable_part'])}** | {pct(o['compiles'])} | {pct(o['checks_pass'])} | "
                     f"{o['iou']['mean']:.3f} | {o['right_part']['k']} | {vs} |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(test_table())
    print()
    print(real_table())
