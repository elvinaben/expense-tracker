import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.deps import Deps  # noqa: E402
from app.kb import KnowledgeBase  # noqa: E402
from app.llm import Llm  # noqa: E402


class FakeLlm(Llm):
    """No network. `answers` (dict) enables text categorization; `receipt` (dict) enables receipt OCR."""

    def __init__(self, settings, answers=None, receipt=None):
        self.settings = settings
        self.answers = answers
        self.receipt = receipt
        self.calls = []

    @property
    def text_available(self):
        return self.answers is not None

    @property
    def receipt_available(self):
        return self.receipt is not None

    async def parse_receipt(self, image, media_type):
        return self.receipt

    async def categorize(self, items, categories):
        self.calls.append(items)
        return [(self.answers.get(i.lower(), "Other"), 0.9 if i.lower() in self.answers else 0.3) for i in items]


@pytest.fixture(autouse=True)
def _clean_pending():
    from app import handlers
    handlers.PENDING.clear()
    yield
    handlers.PENDING.clear()


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ADMIN_IDS", "999")
    s = load_settings()
    return s


@pytest.fixture
def deps(settings):
    conn = db.connect(":memory:")
    db.seed_default_categories(conn, settings.default_categories)
    kb = KnowledgeBase(conn, settings.kb_rules_path, settings.accept_score, settings.suggest_score)
    kb.load_seed(settings.kb_seed_path)
    return Deps(settings=settings, conn=conn, kb=kb, llm=FakeLlm(settings))
