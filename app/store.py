"""Talks to Supabase: sign-in and the database."""

import logging
import time

import httpx
from postgrest.exceptions import APIError
from supabase import AsyncClient, acreate_client

from . import config
from .errors import MESSAGES, GameError

log = logging.getLogger("farm")
_db: AsyncClient | None = None
# Sign-in goes over its own connection: signing a player in on the database client would swap
# its secret key for that player's token.
_auth: httpx.AsyncClient | None = None
_known: dict[str, tuple[str, float]] = {}  # access token -> (player, checked until)


async def open_() -> None:
	global _db, _auth
	_db = await acreate_client(config.SUPABASE_URL, config.SUPABASE_SECRET_KEY)
	_auth = httpx.AsyncClient(
		base_url=config.SUPABASE_URL + "/auth/v1", headers={"apikey": config.SUPABASE_PUBLISHABLE_KEY}, timeout=15)


async def close() -> None:
	if _auth is not None:
		await _auth.aclose()


def table(name: str):
	return _db.table(name)


async def run(query):
	"""Runs a query or function and gives back its data. Game rules that say no become a GameError."""
	try:
		answer = await query.execute()
	except APIError as error:
		if error.message in MESSAGES:
			raise GameError(error.message) from None
		log.error("database: %s", error)
		raise GameError("server") from None
	except httpx.HTTPError as error:
		log.error("database unreachable: %r", error)
		raise GameError("server") from None
	return answer.data


async def call(function: str, **values):
	return await run(_db.rpc(function, {"p_" + key: value for key, value in values.items()}))


async def one(query) -> dict | None:
	rows = await run(query.limit(1))
	return rows[0] if rows else None


# ---- sign-in ----

async def _token(grant: str, body: dict, refused: str) -> dict:
	try:
		answer = await _auth.post("/token", params={"grant_type": grant}, json=body)
	except httpx.HTTPError as error:
		log.error("sign-in unreachable: %r", error)
		raise GameError("server") from None
	if answer.status_code >= 500 or answer.status_code == 429:
		raise GameError("server")
	if answer.status_code != 200:
		raise GameError(refused)
	return answer.json()


async def exchange(auth_code: str, verifier: str) -> dict:
	return await _token("pkce", {"auth_code": auth_code, "code_verifier": verifier}, "bad_code")


async def refresh(refresh_token: str) -> dict:
	return await _token("refresh_token", {"refresh_token": refresh_token}, "sign_in")


async def player_of(token: str) -> str:
	"""The player an access token belongs to. Answers are remembered for a minute."""
	now = time.monotonic()
	known = _known.get(token)
	if known and known[1] > now:
		return known[0]
	try:
		answer = await _auth.get("/user", headers={"Authorization": f"Bearer {token}"})
	except httpx.HTTPError as error:
		log.error("sign-in unreachable: %r", error)
		raise GameError("server") from None
	if answer.status_code >= 500 or answer.status_code == 429:
		raise GameError("server")
	if answer.status_code != 200:
		raise GameError("sign_in")
	if len(_known) > 5000:
		_known.clear()
	player = answer.json()["id"]
	_known[token] = (player, now + 60)
	return player
