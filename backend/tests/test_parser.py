import httpx
import pytest

from app.config import settings
from app.parsing import ExtractionError, extract_text, parse_resume, score_match
from app.parsing import parser as parser_mod
from app.parsing.parser import parse_with_rules

from .conftest import SAMPLE_RESUME


def test_extract_strips_bom_and_crlf():
    text = extract_text(SAMPLE_RESUME.encode("utf-8"), "text/plain", "cv.txt")
    assert not text.startswith("﻿")
    assert "\r" not in text
    assert text.splitlines()[0] == "PRIYA SHARMA"


def test_unsupported_file_type_is_rejected():
    with pytest.raises(ExtractionError):
        extract_text(b"PK\x03\x04", "application/zip", "cv.zip")


def test_rules_parser_extracts_profile():
    parsed = parse_with_rules(extract_text(SAMPLE_RESUME.encode(), "text/plain", "cv.txt"))
    assert parsed.name == "Priya Sharma"
    assert parsed.email == "priya.sharma@example.com"
    assert parsed.phone and parsed.phone.replace(" ", "").endswith("9876543210")
    assert parsed.years_experience == 3
    assert {"python", "fastapi", "postgresql", "docker", "react", "git"} <= set(parsed.skills)
    assert parsed.parsed_by == "rules"


import pytest as _pytest


@_pytest.mark.parametrize(
    "line, digits",
    [
        ("+91 98765 43210", "919876543210"),  # 5+5 grouping broke the first regex version
        ("(415) 555-0100", "4155550100"),
        ("020-2345-6789", "02023456789"),
    ],
)
def test_phone_formats(line, digits):
    parsed = parse_with_rules(f"Jane Doe\nB.Tech 2023 - 2027\n{line}")
    assert parsed.phone is not None
    assert "".join(ch for ch in parsed.phone if ch.isdigit()) == digits


def test_skill_matching_uses_word_boundaries():
    parsed = parse_with_rules("Jane Doe\nGood at JavaScript and teamwork")
    assert "javascript" in parsed.skills
    assert "java" not in parsed.skills  # not a substring match on "javascript"
    assert "go" not in parsed.skills  # not a substring match on "good"


def test_score_match():
    assert score_match(["python", "sql"], ["Python", "SQL", "Docker", "AWS"]) == 50
    assert score_match(["python"], []) == 0


def test_llm_failure_falls_back_to_rules(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")

    def boom(_text):
        raise httpx.ConnectError("network down")

    monkeypatch.setattr(parser_mod, "parse_with_llm", boom)
    parsed = parse_resume("Jane Doe\njane@x.io\nPython developer")
    assert parsed.parsed_by == "rules"
    assert parsed.email == "jane@x.io"


def test_llm_gaps_are_filled_by_rules(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")
    monkeypatch.setattr(
        parser_mod,
        "parse_with_llm",
        lambda _t: parser_mod.ParsedResume(name="Jane Doe", skills=["Python"], parsed_by="llm"),
    )
    parsed = parse_resume("Jane Doe\njane@x.io\n+1 415 555 0100\nPython developer")
    assert parsed.parsed_by == "llm"
    assert parsed.email == "jane@x.io"  # LLM missed it, regex filled it in
    assert parsed.skills == ["python"]
