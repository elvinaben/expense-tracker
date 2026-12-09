from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .config import Settings
from .kb import KnowledgeBase
from .llm import Llm


@dataclass
class Deps:
    settings: Settings
    conn: sqlite3.Connection
    kb: KnowledgeBase
    llm: Llm
