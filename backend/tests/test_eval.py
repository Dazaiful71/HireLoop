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
