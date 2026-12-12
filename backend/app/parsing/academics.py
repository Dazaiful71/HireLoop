"""CGPA and graduation year from resume text (rule-based; Gemini also returns both when configured).

Deliberately conservative: a value is only taken when the resume states it clearly. A wrong CGPA
would wrongly flag someone as ineligible, while a missing one is shown as "unknown" for a human to
check, so when in doubt this returns None.
"""

import re

# "CGPA: 8.19/10", "CGPA 8.19", "C.G.P.A - 8.2 / 10", "CPI: 9.1", "GPA 3.6/4.0"
CGPA_RE = re.compile(
    r"\b(?:c\.?\s?g\.?\s?p\.?\s?a|cpi|gpa)\b[^0-9\n]{0,15}(\d{1,2}(?:\.\d{1,2})?)(?:\s*/\s*(\d{1,2}(?:\.\d{1,2})?))?",
    re.I,
)
EDUCATION_WORDS = re.compile(
    r"\b(b\.?\s?tech|b\.?\s?e\b|m\.?\s?tech|b\.?\s?sc|m\.?\s?sc|bca|mca|bachelor|master|degree|"
    r"university|institute|college|graduat\w*|class of|batch|expected)\b",
    re.I,
)
YEAR_RANGE_RE = re.compile(r"\b((?:19|20)\d{2})\s*[-–—to]+\s*((?:19|20)\d{2})\b")
SINGLE_YEAR_RE = re.compile(
    r"\b(?:class of|batch(?: of)?|graduat\w*(?: in)?|expected(?: graduation)?:?)\s*[:\-]?\s*((?:19|20)\d{2})\b", re.I
)


def extract_cgpa(text: str) -> float | None:
    """CGPA on a 10-point scale, or None. 4-point GPAs and percentages are not converted:
    there is no single correct conversion, and a guessed one could wrongly fail someone."""
    for match in CGPA_RE.finditer(text):
        value = float(match.group(1))
        scale = float(match.group(2)) if match.group(2) else 10.0
        if scale != 10.0:
            return None  # e.g. 3.6/4: stated, but not comparable with a /10 cutoff
        if 0 < value <= 10:
            return value
    return None


def extract_graduation_year(text: str) -> int | None:
    """The latest end year of a date range (or "class of"/"expected" year) on an education line.
    Work-experience lines are ignored, so "Intern, 2024 - 2025" doesn't become a graduation year."""
    years = []
    for line in text.split("\n"):
        if not EDUCATION_WORDS.search(line):
            continue
        years += [int(end) for _start, end in YEAR_RANGE_RE.findall(line)]
        years += [int(y) for y in SINGLE_YEAR_RE.findall(line)]
    return max(years) if years else None
