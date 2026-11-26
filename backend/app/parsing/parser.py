"""Turn resume text into a structured candidate profile.

Two strategies:
  * LLM (Gemini) when GEMINI_API_KEY is set: better at names and messy layouts.
  * Rule-based fallback: regexes + a skills dictionary. Always available, used for tests,
    and used automatically if the LLM call fails or returns invalid JSON.
"""

import json
import logging
import re

import httpx
from pydantic import BaseModel, ValidationError, field_validator

from ..config import settings

log = logging.getLogger(__name__)

KNOWN_SKILLS = [
    "python", "java", "javascript", "typescript", "c++", "c#", "go", "rust", "sql", "kotlin", "swift",
    "react", "next.js", "node.js", "express", "django", "flask", "fastapi", "spring boot", "angular", "vue",
    "postgresql", "mysql", "mongodb", "redis", "elasticsearch", "kafka", "rabbitmq",
    "docker", "kubernetes", "aws", "gcp", "azure", "terraform", "linux", "git", "ci/cd",
    "machine learning", "deep learning", "nlp", "pytorch", "tensorflow", "scikit-learn", "pandas", "numpy",
    "llm", "rag", "langchain", "langgraph", "prompt engineering",
    "figma", "power bi", "excel", "tableau", "rest api", "graphql", "websockets",
]

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Loose on purpose (handles "+91 98765 43210", "(415) 555-0100", "020-2345-6789"); the digit
# count check in parse_with_rules filters out dates, years and other number runs.
# Spaces/tabs only (not \s): otherwise "2023 - 2027\n(415) 555-0100" merges into one bogus match.
PHONE_RE = re.compile(r"\+?\(?\d[\d \t().-]{8,18}\d")
YEARS_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)\b(?:\s+of)?(?:\s+\w+){0,2}\s+experience", re.I)
HEADING_WORDS = {"resume", "curriculum vitae", "cv", "profile", "summary", "contact"}


class ParsedResume(BaseModel):
    name: str = "Unknown"
    email: str | None = None
    phone: str | None = None
    skills: list[str] = []
    years_experience: float | None = None
    parsed_by: str = "rules"

    @field_validator("skills")
    @classmethod
    def dedupe_skills(cls, v: list[str]) -> list[str]:
        seen, out = set(), []
        for s in v:
            key = s.strip().lower()
            if key and key not in seen:
                seen.add(key)
                out.append(key)
        return out


def _skill_in_text(skill: str, lowered: str) -> bool:
    # Word boundaries stop "go" matching "good" and "java" matching "javascript".
    pattern = r"(?<![\w+#.])" + re.escape(skill) + r"(?![\w+#])"
    return re.search(pattern, lowered) is not None


def _guess_name(lines: list[str]) -> str:
    for line in lines[:6]:
        clean = line.strip()
        if not clean or EMAIL_RE.search(clean) or any(ch.isdigit() for ch in clean):
            continue
        if clean.lower() in HEADING_WORDS:
            continue
        words = clean.split()
        if 1 < len(words) <= 4 and all(w[0].isalpha() for w in words):
            return " ".join(w.capitalize() if w.isupper() or w.islower() else w for w in words)
    return "Unknown"


def parse_with_rules(text: str) -> ParsedResume:
    lowered = text.lower()
    email = EMAIL_RE.search(text)
    phone = None
    for match in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if 10 <= len(digits) <= 13:
            phone = match.group().strip()
            break
    years = [float(m.group(1)) for m in YEARS_RE.finditer(text)]
    return ParsedResume(
        name=_guess_name(text.split("\n")),
        email=email.group() if email else None,
        phone=phone,
        skills=[s for s in KNOWN_SKILLS if _skill_in_text(s, lowered)],
        years_experience=max(years) if years else None,
        parsed_by="rules",
    )


LLM_PROMPT = """Extract the candidate profile from this resume. Reply with JSON only, no prose, using exactly
these keys: "name" (string), "email" (string or null), "phone" (string or null),
"skills" (array of short lowercase technical skill names), "years_experience" (number or null; total
professional experience, 0 for students with only internships).

Resume:
---
{text}
---"""


def parse_with_llm(text: str) -> ParsedResume:
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent"
    )
    body = {
        "contents": [{"parts": [{"text": LLM_PROMPT.format(text=text[:12000])}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
    }
    resp = httpx.post(url, params={"key": settings.gemini_api_key}, json=body, timeout=30)
    resp.raise_for_status()
    raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    data = json.loads(raw)
    return ParsedResume(**data, parsed_by="llm")


def parse_resume(text: str) -> ParsedResume:
    rules = parse_with_rules(text)
    if not settings.gemini_api_key:
        return rules
    try:
        llm = parse_with_llm(text)
    except (httpx.HTTPError, KeyError, IndexError, json.JSONDecodeError, ValidationError, TypeError) as exc:
        log.warning("LLM parsing failed, using rule-based parser: %s", exc)
        return rules
    # The regexes are very reliable for email/phone; fill any gaps the LLM left.
    llm.email = llm.email or rules.email
    llm.phone = llm.phone or rules.phone
    if llm.name in ("", "Unknown"):
        llm.name = rules.name
    return llm


def score_match(candidate_skills: list[str], required_skills: list[str]) -> int:
    """Percentage of the job's required skills the candidate has (0-100)."""
    required = {s.strip().lower() for s in required_skills if s.strip()}
    if not required:
        return 0
    have = {s.lower() for s in candidate_skills}
    return round(100 * len(required & have) / len(required))
