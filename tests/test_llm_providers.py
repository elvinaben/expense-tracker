"""Gemini / Anthropic request shape, JSON handling and quota mapping, with fake SDK clients (no network)."""
import asyncio
from types import SimpleNamespace

import pytest

from app.config import load_settings
from app.llm import Llm, QuotaError, extract_json


def make(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    s = load_settings()
    return s


class FakeGemini:
    def __init__(self, text=None, exc=None):
        self.calls, self._text, self._exc = [], text, exc
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._gen))

    async def _gen(self, **kw):
        self.calls.append(kw)
        if self._exc:
            raise self._exc
        return SimpleNamespace(text=self._text)


def llm_with(settings, gemini):
    llm = Llm(settings)
    llm._gemini = gemini
    return llm


def test_extract_json_tolerates_fences():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('here: {"a": 1} done') == {"a": 1}


def test_receipt_via_gemini_sends_image_and_json_mime(monkeypatch):
    s = make(monkeypatch, GEMINI_API_KEY="k")
    g = FakeGemini('{"is_receipt": true, "merchant": "X", "date": null, "total": 5000, "items": [{"description": "a", "amount": 5000}]}')
    llm = llm_with(s, g)
    assert s.llm_receipt == "gemini" and llm.receipt_available and not llm.text_available
    data = asyncio.run(llm.parse_receipt(b"\xff\xd8jpeg", "image/jpeg"))
    assert data["items"][0]["amount"] == 5000
    call = g.calls[0]
    assert call["model"] == s.model_gemini
    parts = call["contents"]
    assert parts[0].inline_data.mime_type == "image/jpeg" and parts[0].inline_data.data == b"\xff\xd8jpeg"
    assert call["config"].response_mime_type == "application/json" and call["config"].temperature == 0
    assert "receipt" in call["config"].system_instruction.lower()


def test_gemini_quota_error_is_mapped(monkeypatch):
    s = make(monkeypatch, GEMINI_API_KEY="k")
    llm = llm_with(s, FakeGemini(exc=RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")))
    with pytest.raises(QuotaError):
        asyncio.run(llm.parse_receipt(b"x", "image/jpeg"))


def test_gemini_empty_response_is_an_error(monkeypatch):
    s = make(monkeypatch, GEMINI_API_KEY="k")
    llm = llm_with(s, FakeGemini(text=None))
    with pytest.raises(ValueError):
        asyncio.run(llm.parse_receipt(b"x", "image/jpeg"))


def test_no_key_means_unavailable(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    s = load_settings()
    llm = Llm(s)
    assert not llm.receipt_available and "KEY KOSONG" in llm.describe()
