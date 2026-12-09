"""Load settings from config.yaml (non-secret) and .env (secrets)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    bot_token: str
    anthropic_api_key: str
    gemini_api_key: str
    llm_text: str          # none | anthropic | gemini  (categorize items the KB cannot match)
    llm_receipt: str       # none | anthropic | gemini  (read receipt photos)
    model_gemini: str
    accept_score: float
    suggest_score: float
    admin_ids: set[int]
    db_path: Path
    data_dir: Path
    kb_seed_path: Path
    kb_rules_path: Path
    prompts_dir: Path
    model_text: str
    model_vision: str
    low_confidence: float
    promotion_threshold: int
    default_timezone: str
    default_categories: list[str]
    max_item_buttons: int


def _ids(raw: str) -> set[int]:
    return {int(x) for x in raw.replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()}


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
    models = cfg.get("models", {})
    kb = cfg.get("kb", {})
    cats = cfg.get("categories") or ["Other"]
    if "Other" not in cats:
        cats.append("Other")
    db_path = ROOT / os.getenv("DB_PATH", "data/bot.db")
    return Settings(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", "").strip(),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        llm_text=str(cfg.get("llm", {}).get("text", "none")).lower(),
        llm_receipt=str(cfg.get("llm", {}).get("receipt", "none")).lower(),
        model_gemini=models.get("gemini", "gemini-3.1-flash-lite"),
        accept_score=float(cfg.get("matching", {}).get("accept_score", 0.85)),
        suggest_score=float(cfg.get("matching", {}).get("suggest_score", 0.70)),
        admin_ids=_ids(os.getenv("ADMIN_IDS", "")),
        db_path=db_path,
        data_dir=db_path.parent,
        kb_seed_path=ROOT / kb.get("seed_path", "kb/kb_seed.csv"),
        kb_rules_path=ROOT / kb.get("rules_path", "kb/rules.yaml"),
        prompts_dir=ROOT / "prompts",
        model_text=models.get("text", "claude-haiku-5-5"),
        model_vision=models.get("vision", "claude-sonnet-5-5"),
        low_confidence=float(cfg.get("categorization", {}).get("low_confidence", 0.6)),
        promotion_threshold=int(kb.get("promotion_threshold", 3)),
        default_timezone=cfg.get("timezone", "Asia/Jakarta"),
        default_categories=cats,
        max_item_buttons=int(cfg.get("limits", {}).get("max_item_buttons", 30)),
    )
