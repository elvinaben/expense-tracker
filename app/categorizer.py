"""KB + matching score first. The LLM (if llm.text is configured) only sees items the KB could not place confidently.
Without it, misses become 'Other' (flagged uncertain) and weak matches stay as flagged suggestions."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .kb import KnowledgeBase
from .llm import Llm

log = logging.getLogger(__name__)


@dataclass
class Result:
    category: str
    confidence: float
    source: str  # user_kb | global_kb | ai_inference


async def categorize_many(kb: KnowledgeBase, llm: Llm, user_id: int, descs: list[str],
                          categories: list[str], low_conf: float = 0.6) -> list[Result]:
    results: list[Result | None] = []
    uncertain: list[int] = []   # misses and weak suggestions
    for i, d in enumerate(descs):
        hit = kb.lookup(user_id, d)
        if hit:
            results.append(Result(hit.category, hit.confidence, hit.source))
            if hit.confidence < low_conf:
                uncertain.append(i)
        else:
            results.append(None)
            uncertain.append(i)
    guesses: dict[int, tuple[str, float]] = {}
    if uncertain and llm.text_available:
        try:
            out = await llm.categorize([descs[i] for i in uncertain], categories)
            guesses = dict(zip(uncertain, out))
        except Exception:
            log.exception("LLM categorization failed; keeping KB suggestions / Other")
    for i in uncertain:
        cur = results[i]
        g = guesses.get(i)
        if g and (cur is None or g[1] > cur.confidence):
            results[i] = Result(g[0], g[1], "ai_inference")
        elif cur is None:
            results[i] = Result("Other", 0.3, "ai_inference")
    return results  # type: ignore[return-value]
