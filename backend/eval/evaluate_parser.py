"""Measure how accurately each parser extracts candidate profiles from a labelled set of resumes.

Answers the PRD question "is LLM parsing worth the cost?" with numbers instead of a feeling.

    cd backend
    python -m eval.evaluate_parser                 # rule-based parser only (no API key needed)
    GEMINI_API_KEY=... python -m eval.evaluate_parser --llm --out eval/report.md

Parsers compared:
  rules   regexes + skills dictionary (always available)
  llm     Gemini alone
  hybrid  what production uses: Gemini, with regex filling the gaps and taking over on failure

Fields: name, email, phone (compared on digits, ignoring country code and formatting), years of
experience (within 0.5 years) and skills (precision / recall / F1 against the labelled set).

The dataset (eval/dataset) is synthetic, written to include the formats that broke the parser
before: Indian phone groupings, names after a "RESUME" heading, a title on the name line, roll
numbers that look like phone numbers, experience given in months, skills written as aliases.
Add your own anonymised resumes to it; never commit real people's data.
"""

import argparse
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.parsing.extract import extract_text  # noqa: E402
from app.parsing.parser import ParsedResume, canonical_skills, parse_resume, parse_with_llm, parse_with_rules  # noqa: E402

DATASET = Path(__file__).parent / "dataset"
FIELDS = ("name", "email", "phone", "years_experience")


def load_cases(dataset: Path = DATASET) -> list[tuple[str, str, dict]]:
    labels = json.loads((dataset / "labels.json").read_text(encoding="utf-8"))
    cases = []
    for filename, label in sorted(labels.items()):
        text = extract_text((dataset / filename).read_bytes(), "text/plain", filename)
        cases.append((filename, text, label))
    return cases


def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().split())


def field_correct(field: str, got, want) -> bool:
    if field == "phone":
        digits = re.sub(r"\D", "", got or "")
        return bool(want) and digits.endswith(want)
    if field == "years_experience":
        if want is None or got is None:
            return want is None and got is None
        return abs(float(got) - float(want)) <= 0.5
    return _norm(got) == _norm(want)


def evaluate(parse: Callable[[str], ParsedResume], cases: list[tuple[str, str, dict]]) -> dict:
    correct = {f: 0 for f in FIELDS}
    tp = fp = fn = 0
    misses: list[str] = []
    for filename, text, label in cases:
        try:
            parsed = parse(text)
        except Exception as exc:  # an LLM error counts as getting every field wrong
            misses.append(f"{filename}: parser error {exc!r}")
            fn += len(label["skills"])
            continue
        for field in FIELDS:
            got = getattr(parsed, field)
            if field_correct(field, got, label[field]):
                correct[field] += 1
            else:
                misses.append(f"{filename}: {field} = {got!r}, expected {label[field]!r}")
        got_skills, want_skills = set(canonical_skills(parsed.skills)), set(label["skills"])
        tp += len(got_skills & want_skills)
        fp += len(got_skills - want_skills)
        fn += len(want_skills - got_skills)
        if want_skills - got_skills:
            misses.append(f"{filename}: missed skills {sorted(want_skills - got_skills)}")

    n = len(cases)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "cases": n,
        **{f"{f}_accuracy": correct[f] / n for f in FIELDS},
        "skills_precision": precision,
        "skills_recall": recall,
        "skills_f1": f1,
        "misses": misses,
    }


def to_markdown(results: dict[str, dict]) -> str:
    names = list(results)
    rows = [
        ("Name", "name_accuracy"),
        ("Email", "email_accuracy"),
        ("Phone", "phone_accuracy"),
        ("Years of experience", "years_experience_accuracy"),
        ("Skills precision", "skills_precision"),
        ("Skills recall", "skills_recall"),
        ("Skills F1", "skills_f1"),
    ]
    cases = results[names[0]]["cases"]
    lines = [
        f"Parser accuracy on {cases} labelled resumes",
        "",
        "| Field | " + " | ".join(names) + " |",
        "| --- | " + " | ".join("---:" for _ in names) + " |",
    ]
    for label, key in rows:
        lines.append(f"| {label} | " + " | ".join(f"{results[n][key]:.0%}" for n in names) + " |")
    for n in names:
        if results[n]["misses"]:
            lines += ["", f"**{n}: what it got wrong**", ""]
            lines += [f"- {m}" for m in results[n]["misses"]]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--llm", action="store_true", help="also evaluate Gemini (needs GEMINI_API_KEY)")
    ap.add_argument("--out", type=Path, help="write the markdown report to this file")
    args = ap.parse_args()

    cases = load_cases()
    results = {"rules": evaluate(parse_with_rules, cases)}
    if args.llm:
        from app.config import settings

        if not settings.gemini_api_key:
            sys.exit("--llm needs GEMINI_API_KEY")
        results["llm"] = evaluate(parse_with_llm, cases)
        results["hybrid"] = evaluate(parse_resume, cases)

    report = to_markdown(results)
    print(report)
    if args.out:
        args.out.write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
