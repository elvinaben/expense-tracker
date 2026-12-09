"""Optional LLM calls, routed by config.yaml `llm:`.

  receipt  -> read a receipt photo (OCR) and return merchant / date / total / items. Categories are NOT asked from the
              model: items go through the same KB + matching-score path as typed messages (so your own corrections apply).
  text     -> categorize items the KB could not match (default: none).

Providers: none | anthropic | gemini. Prompts live in prompts/*.txt and are re-read on every call.
"""
from __future__ import annotations

import json
import logging
import re

from .config import Settings

log = logging.getLogger(__name__)

PROVIDERS = ("none", "anthropic", "gemini")


class QuotaError(RuntimeError):
    """Provider says we are out of quota / rate limited (e.g. Gemini free tier)."""


def extract_json(text: str) -> dict:
    """Tolerate accidental code fences or preamble around a JSON object."""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


def _is_quota(exc: Exception) -> bool:
    msg = str(exc)
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "rate_limit" in msg.lower() or "quota" in msg.lower()


class Llm:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._anthropic = None
        self._gemini = None
        used = {settings.llm_text, settings.llm_receipt}
        if "anthropic" in used and settings.anthropic_api_key:
            from anthropic import AsyncAnthropic
            self._anthropic = AsyncAnthropic(api_key=settings.anthropic_api_key)
        if "gemini" in used and settings.gemini_api_key:
            from google import genai
            self._gemini = genai.Client(api_key=settings.gemini_api_key)

    # ------------------------------------------------------------ availability
    def _ready(self, provider: str) -> bool:
        return (provider == "anthropic" and self._anthropic is not None) or \
               (provider == "gemini" and self._gemini is not None)

    @property
    def text_available(self) -> bool:
        return self._ready(self.settings.llm_text)

    @property
    def receipt_available(self) -> bool:
        return self._ready(self.settings.llm_receipt)

    def describe(self) -> str:
        def one(role: str, provider: str) -> str:
            if provider == "none":
                return f"{role}=none"
            return f"{role}={provider}" + ("" if self._ready(provider) else " (KEY KOSONG, nonaktif)")
        return one("teks", self.settings.llm_text) + ", " + one("struk", self.settings.llm_receipt)

    async def check_models(self) -> None:
        """Warn at startup when the configured Gemini model does not exist for this key."""
        if not self._gemini:
            return
        try:
            names = []
            pager = await self._gemini.aio.models.list()
            async for m in pager:
                names.append(m.name.removeprefix("models/"))
            if self.settings.model_gemini not in names:
                flash = sorted(n for n in names if "flash" in n)[:12]
                log.warning("Model Gemini '%s' tidak ditemukan untuk key ini. Ganti models.gemini di config.yaml. "
                            "Contoh yang tersedia: %s", self.settings.model_gemini, ", ".join(flash) or "(kosong)")
        except Exception as e:  # never block startup on this
            log.warning("Tidak bisa memverifikasi model Gemini (%s)", type(e).__name__)

    def _prompt(self, name: str) -> str:
        return (self.settings.prompts_dir / name).read_text(encoding="utf-8")

    # ------------------------------------------------------------ text categorization
    async def categorize(self, items: list[str], categories: list[str]) -> list[tuple[str, float]]:
        """Return [(category, confidence)] in input order. Invalid answers become ('Other', 0.3)."""
        payload = json.dumps({"categories": categories, "items": items}, ensure_ascii=False)
        system = self._prompt("categorize.txt")
        provider = self.settings.llm_text
        try:
            if provider == "anthropic":
                resp = await self._anthropic.messages.create(
                    model=self.settings.model_text, max_tokens=1500, temperature=0, system=system,
                    messages=[{"role": "user", "content": payload}])
                raw = resp.content[0].text
            elif provider == "gemini":
                from google.genai import types
                resp = await self._gemini.aio.models.generate_content(
                    model=self.settings.model_gemini, contents=payload,
                    config=types.GenerateContentConfig(system_instruction=system, temperature=0,
                                                       response_mime_type="application/json"))
                raw = resp.text
            else:
                raise RuntimeError("llm.text is none")
        except Exception as e:
            if _is_quota(e):
                raise QuotaError(str(e)) from e
            raise
        results = extract_json(raw).get("results", [])
        by_item = {str(r.get("item", "")).strip().lower(): r for r in results if isinstance(r, dict)}
        out: list[tuple[str, float]] = []
        for i, item in enumerate(items):
            r = results[i] if i < len(results) and isinstance(results[i], dict) else by_item.get(item.strip().lower(), {})
            cat, conf = r.get("category"), r.get("confidence", 0.3)
            if cat not in categories:
                cat, conf = "Other", 0.3
            try:
                conf = max(0.0, min(1.0, float(conf)))
            except (TypeError, ValueError):
                conf = 0.3
            out.append((cat, conf))
        return out

    # ------------------------------------------------------------ receipt OCR
    async def parse_receipt(self, image: bytes, media_type: str) -> dict:
        """-> {"is_receipt": bool, "merchant": str|None, "date": "YYYY-MM-DD"|None, "total": int|None,
               "items": [{"description": str, "amount": int}]}"""
        system = self._prompt("receipt.txt")
        provider = self.settings.llm_receipt
        try:
            if provider == "gemini":
                from google.genai import types
                resp = await self._gemini.aio.models.generate_content(
                    model=self.settings.model_gemini,
                    contents=[types.Part.from_bytes(data=image, mime_type=media_type), "Extract this receipt."],
                    config=types.GenerateContentConfig(system_instruction=system, temperature=0,
                                                       response_mime_type="application/json"))
                if not resp.text:
                    raise ValueError("Gemini returned no text (blocked or empty)")
                return extract_json(resp.text)
            if provider == "anthropic":
                import base64
                resp = await self._anthropic.messages.create(
                    model=self.settings.model_vision, max_tokens=3000, temperature=0, system=system,
                    messages=[{"role": "user", "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                                     "data": base64.b64encode(image).decode()}},
                        {"type": "text", "text": "Extract this receipt."}]}])
                return extract_json(resp.content[0].text)
            raise RuntimeError("llm.receipt is none")
        except Exception as e:
            if _is_quota(e):
                raise QuotaError(str(e)) from e
            raise
