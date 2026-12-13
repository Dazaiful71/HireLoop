"""Tune the AI fit threshold on labelled (skill, resume line) pairs.

The AI fit score counts a required skill when the most similar resume line reaches
settings.semantic_threshold (cosine similarity). Too low and the score over-credits people; too
high and it misses real matches. This script measures both at a range of thresholds:

    cd backend
    GEMINI_API_KEY=... python -m eval.evaluate_semantic

Each pair in semantic_pairs.json says whether a resume line really is evidence for a skill
("Deployed microservices on k8s clusters" -> kubernetes: yes; "Built a React dashboard" ->
kubernetes: no). Pick the threshold with the best F1 (or a higher one if over-crediting is worse
for you), set SEMANTIC_THRESHOLD, and only then rank the board by AI fit.
"""

import json
import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.parsing.gemini import cosine  # noqa: E402

PAIRS = Path(__file__).parent / "semantic_pairs.json"
THRESHOLDS = [round(0.50 + 0.05 * i, 2) for i in range(10)]  # 0.50 .. 0.95


def load_pairs(path: Path = PAIRS) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def similarities(pairs: list[dict], embed: Callable[[list[str]], list[list[float]]]) -> list[float]:
    texts = list(dict.fromkeys([p["skill"] for p in pairs] + [p["text"] for p in pairs]))
    vectors = dict(zip(texts, embed(texts)))
    return [cosine(vectors[p["skill"]], vectors[p["text"]]) for p in pairs]


def score_thresholds(pairs: list[dict], sims: list[float], thresholds: list[float] = THRESHOLDS) -> list[dict]:
    rows = []
    for t in thresholds:
        tp = sum(1 for p, s in zip(pairs, sims) if s >= t and p["match"])
        fp = sum(1 for p, s in zip(pairs, sims) if s >= t and not p["match"])
        fn = sum(1 for p, s in zip(pairs, sims) if s < t and p["match"])
        precision = tp / (tp + fp) if tp + fp else 1.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        rows.append({"threshold": t, "precision": precision, "recall": recall, "f1": f1})
    return rows


def best(rows: list[dict]) -> dict:
    # Highest F1; on a tie prefer the higher threshold (fewer false credits).
    return max(rows, key=lambda r: (round(r["f1"], 4), r["threshold"]))


def to_markdown(rows: list[dict], n: int) -> str:
    lines = [f"AI fit threshold on {n} labelled pairs", "", "| Threshold | Precision | Recall | F1 |", "| ---: | ---: | ---: | ---: |"]
    for r in rows:
        lines.append(f"| {r['threshold']:.2f} | {r['precision']:.0%} | {r['recall']:.0%} | {r['f1']:.0%} |")
    pick = best(rows)
    lines += ["", f"Best F1 at {pick['threshold']:.2f}. Set SEMANTIC_THRESHOLD={pick['threshold']:.2f}."]
    return "\n".join(lines) + "\n"


def main() -> None:
    from app.config import settings
    from app.parsing import gemini

    if not settings.gemini_api_key:
        sys.exit("This needs GEMINI_API_KEY (it calls the embedding model).")
    pairs = load_pairs()
    print(to_markdown(score_thresholds(pairs, similarities(pairs, gemini.embed)), len(pairs)))


if __name__ == "__main__":
    main()
