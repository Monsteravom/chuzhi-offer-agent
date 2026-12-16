"""Project paths and settings loaded from .env / environment."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_DIR = ROOT / "db"
FRONTEND_DIR = ROOT / "frontend"

load_dotenv(ROOT / ".env")

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://lab:lab@localhost:5432/lab"
)

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.deepseek.com/v1").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "deepseek-chat").strip()
# auto | llm | fallback
AGENT_MODE = os.getenv("AGENT_MODE", "auto").strip().lower()

RESULT_LABELS = ("AD无奖", "AD小奖", "Offer", "Reject", "Waiting")
COUNTRY = "美国"

TOOL_ROW_LIMIT = 50
TOOL_TIMEOUT_SECONDS = 5.0
