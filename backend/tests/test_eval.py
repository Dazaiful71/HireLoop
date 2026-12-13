"""Accuracy floor for the rule-based parser on the labelled dataset in eval/.

If a parser change makes extraction worse on these resumes, this fails in CI instead of the drop
being noticed by a recruiter. Floors sit a little under the current scores (run
`python -m eval.evaluate_parser` to see them) so small, intended trade-offs don't break the build.
"""

from app.parsing.parser import parse_with_rules
from eval.evaluate_parser import evaluate, load_cases, to_markdown


def test_rule_parser_accuracy_does_not_regress():
    result = evaluate(parse_with_rules, load_cases())
    assert result["cases"] >= 14
    assert result["email_accuracy"] == 1.0
    assert result["name_accuracy"] >= 0.9
    assert result["phone_accuracy"] >= 0.9
    assert result["years_experience_accuracy"] >= 0.8
    assert result["skills_f1"] >= 0.9


def test_report_lists_what_went_wrong():
    report = to_markdown({"rules": evaluate(parse_with_rules, load_cases())})
    assert "| Email |" in report and "what it got wrong" in report


def test_roll_number_is_not_taken_as_phone():
    parsed = parse_with_rules("Aditi Rao\nRoll No: 2021300045\naditi@x.io\n+91 91234 50000")
    assert parsed.phone == "+91 91234 50000"


def test_title_on_the_name_line_is_ignored():
    assert parse_with_rules("Rahul Verma - Software Engineer\nr@x.io").name == "Rahul Verma"
    assert parse_with_rules("Vikram Singh | Data Analyst\nv@x.io").name == "Vikram Singh"


def test_threshold_tuning_finds_the_separating_threshold():
    from eval.evaluate_semantic import best, load_pairs, score_thresholds

    pairs = load_pairs()
    assert len(pairs) >= 30 and {True, False} == {p["match"] for p in pairs}
    # Fake similarities: real matches score 0.8, non-matches 0.6, so 0.65-0.80 separates them perfectly.
    sims = [0.8 if p["match"] else 0.6 for p in pairs]
    rows = score_thresholds(pairs, sims)
    pick = best(rows)
    assert pick["f1"] == 1.0 and pick["threshold"] == 0.8
    assert next(r for r in rows if r["threshold"] == 0.5)["precision"] < 1.0  # too low over-credits


def test_similarities_use_the_embeddings():
    from eval.evaluate_semantic import similarities

    pairs = [{"skill": "a", "text": "x", "match": True}, {"skill": "a", "text": "y", "match": False}]
    vectors = {"a": [1.0, 0.0], "x": [1.0, 0.0], "y": [0.0, 1.0]}
    assert similarities(pairs, lambda texts: [vectors[t] for t in texts]) == [1.0, 0.0]
