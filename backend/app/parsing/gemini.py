"""Small Gemini REST client used by the semantic score and the candidate brief.

Plain HTTP calls with httpx (no SDK), the same way the resume parser calls Gemini. Every function
raises on failure; callers decide what the fallback is.
"""

import json
import math

import httpx

from ..config import settings

BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_BATCH = 100  # Gemini accepts at most 100 texts per batchEmbedContents call


def generate_json(prompt: str, timeout: float = 30) -> dict:
    """Ask the text model for a JSON object (JSON mode, temperature 0) and return it parsed."""
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
    }
    resp = httpx.post(
        f"{BASE_URL}/{settings.gemini_model}:generateContent",
        params={"key": settings.gemini_api_key},
        json=body,
        timeout=timeout,
    )
    resp.raise_for_status()
    raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Gemini returned JSON that is not an object")
    return data


def embed(texts: list[str], timeout: float = 30) -> list[list[float]]:
    """Embedding vector for each text, in the same order."""
    model = settings.gemini_embedding_model
    vectors: list[list[float]] = []
    for start in range(0, len(texts), MAX_BATCH):
        batch = texts[start : start + MAX_BATCH]
        body = {
            "requests": [
                {
                    "model": f"models/{model}",
                    "content": {"parts": [{"text": t}]},
                    "taskType": "SEMANTIC_SIMILARITY",
                }
                for t in batch
            ]
        }
        resp = httpx.post(
            f"{BASE_URL}/{model}:batchEmbedContents",
            params={"key": settings.gemini_api_key},
            json=body,
            timeout=timeout,
        )
        resp.raise_for_status()
        embeddings = resp.json()["embeddings"]
        if len(embeddings) != len(batch):
            raise ValueError("Gemini returned a different number of embeddings than texts sent")
        vectors.extend(e["values"] for e in embeddings)
    return vectors


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0
