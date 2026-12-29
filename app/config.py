"""Every setting comes from the .env file (see .env.example)."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _need(name: str) -> str:
	value = os.getenv(name, "").strip()
	if not value:
		raise SystemExit(f"{name} is missing. Copy .env.example to .env and fill it in.")
	return value


SUPABASE_URL = _need("SUPABASE_URL").rstrip("/")
SUPABASE_PUBLISHABLE_KEY = _need("SUPABASE_PUBLISHABLE_KEY")
SUPABASE_SECRET_KEY = _need("SUPABASE_SECRET_KEY")
PUBLIC_URL = _need("PUBLIC_URL").rstrip("/")
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8000"))

STARTING_MONEY = round(float(os.getenv("STARTING_MONEY", "0")) * 100)
WORLD_PRICE = round(float(os.getenv("WORLD_PRICE", "1000")) * 100)
BAG_SLOTS = int(os.getenv("BAG_SLOTS", "24"))
MAX_PLAYERS_PER_WORLD = int(os.getenv("MAX_PLAYERS_PER_WORLD", "8"))

ADS_MODE = os.getenv("ADS_MODE", "test").strip().lower()
if ADS_MODE not in ("test", "admob"):
	raise SystemExit('ADS_MODE must be "test" or "admob".')
AD_BONUS_PERCENT = int(os.getenv("AD_BONUS_PERCENT", "200"))
AD_DAILY_LIMIT = int(os.getenv("AD_DAILY_LIMIT", "10"))
ADMOB_REWARDED_UNIT_ID = os.getenv("ADMOB_REWARDED_UNIT_ID", "")

# Seconds a catch needs at the very least: cast, wait and pull.
CATCH_SECONDS = 2
# Seconds the stand-in advert must run.
TEST_AD_SECONDS = 5
