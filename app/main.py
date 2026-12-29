"""The Farm Life server."""

import asyncio
import contextlib
import html
import logging
import math
import secrets
import time
import uuid
from datetime import datetime, timezone
from typing import Annotated
from urllib.parse import urlencode

import httpx
from fastapi import Depends, FastAPI, Header, Request, Response, WebSocket
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import ads, catalog, config, errors, hub, store
from .errors import GameError

log = logging.getLogger("farm")
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # none that look alike


@contextlib.asynccontextmanager
async def _life(_: FastAPI):
	await store.open_()
	saving = asyncio.create_task(hub.save_places_forever())
	yield
	saving.cancel()
	await store.close()


app = FastAPI(title="Farm Life", lifespan=_life)
errors.install(app)


def _code(length: int) -> str:
	return "".join(secrets.choice(CODE_LETTERS) for _ in range(length))


async def _signed_in(authorization: Annotated[str, Header()] = "") -> str:
	if not authorization.startswith("Bearer "):
		raise GameError("sign_in")
	return await store.player_of(authorization[7:])


Player = Annotated[str, Depends(_signed_in)]


@app.get("/")
async def health() -> dict:
	return {"farm": "ok", "players": sum(len(r.seats) for r in hub.rooms.values())}


# ---- signing in with Google --------------------------------------------------------------------
# The game makes a secret and opens the browser with its fingerprint. Google and Supabase send the
# browser back here with a long code. The game gets a short one, and trades it in with its secret.

_waiting: dict[str, tuple[str, float]] = {}  # short code -> (Supabase code, valid until)


@app.get("/auth/login-url")
async def login_url(challenge: str) -> dict:
	return {"url": f"{config.SUPABASE_URL}/auth/v1/authorize?" + urlencode({
		"provider": "google", "redirect_to": config.PUBLIC_URL + "/auth/callback",
		"code_challenge": challenge, "code_challenge_method": "s256"})}


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Farm Life</title><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#7d9a52;font:18px/1.5 system-ui,sans-serif;color:#3e2b1e}
main{background:#f6e8c8;border:6px solid #85583a;border-radius:24px;padding:28px 32px;margin:16px;max-width:360px;text-align:center}
h1{margin:0 0 8px;font-size:26px}b{display:block;font:700 40px/1.4 ui-monospace,monospace;letter-spacing:.12em}
a{display:block;background:#3f6b36;color:#fff;text-decoration:none;border-radius:12px;padding:12px;margin:16px 0;font-weight:600}
</style><main>%s</main></html>"""


@app.get("/auth/callback", response_class=HTMLResponse)
async def callback(code: str = "", error_description: str = "") -> HTMLResponse:
	if not code:
		why = html.escape(error_description or "Google did not sign you in.")
		return HTMLResponse(PAGE % f"<h1>That did not work</h1><p>{why}</p><p>Go back to the game and try again.</p>", 400)
	now = time.monotonic()
	for old in [c for c, (_, until) in _waiting.items() if until < now]:
		del _waiting[old]
	short = _code(6)
	_waiting[short] = (code, now + 300)
	return HTMLResponse(PAGE % (
		f'<h1>You are signed in</h1><a href="farmlife://auth?code={short}">Back to the game</a>'
		f"<p>Or type this code in the game:</p><b>{short}</b>"
		"<p>Only use it in a game you opened yourself. Never give it to anybody.</p>"
	), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


class Exchange(BaseModel):
	code: str
	verifier: str


def _session(made: dict) -> dict:
	return {key: made[key] for key in ("access_token", "refresh_token", "expires_in")}


@app.post("/auth/exchange")
async def exchange(body: Exchange) -> dict:
	short = body.code.strip().upper()
	code, until = _waiting.get(short, ("", 0.0))
	if until < time.monotonic():
		raise GameError("bad_code")
	made = await store.exchange(code, body.verifier)
	_waiting.pop(short, None)
	user = made["user"]
	about = user.get("user_metadata") or {}
	first = str(about.get("full_name") or about.get("name") or "Farmer").split()[:1]
	name = _name(first[0] if first else "Farmer", 16) or "Farmer"
	await store.run(store.table("profiles").upsert(
		{"id": user["id"], "name": name, "money": config.STARTING_MONEY, "look": catalog.STARTER_LOOK},
		on_conflict="id", ignore_duplicates=True))
	return _session(made)


class Refresh(BaseModel):
	refresh_token: str


@app.post("/auth/refresh")
async def refresh(body: Refresh) -> dict:
	return _session(await store.refresh(body.refresh_token))


# ---- the player --------------------------------------------------------------------------------

def _name(text: str, longest: int) -> str | None:
	text = " ".join("".join(c for c in text if c.isprintable()).split())
	return text if 2 <= len(text) <= longest else None


async def _profile(player: str) -> dict:
	found = await store.one(store.table("profiles").select("*").eq("id", player))
	if found is None:
		raise GameError("sign_in")
	return found


async def _items(player: str) -> list[dict]:
	return await store.run(store.table("items").select("id, kind, item, grams, value").eq("player_id", player).order("id"))


@app.get("/me")
async def me(player: Player) -> dict:
	profile, items = await asyncio.gather(_profile(player), _items(player))
	return {
		"id": player, "name": profile["name"], "money": profile["money"], "look": profile["look"],
		"current_world": profile["current_world"], "items": items,
		"world_price": config.WORLD_PRICE if profile["worlds_created"] else 0,
		"bag_slots": config.BAG_SLOTS, "ad_bonus": config.AD_BONUS_PERCENT,
		"shop": [{"item": k, "name": n, "price": p} for k, (n, p) in catalog.SHOP.items()],
		"free": sorted(catalog.FREE),
	}


class Change(BaseModel):
	name: str | None = None
	look: dict | None = None


@app.patch("/me")
async def change_me(body: Change, player: Player) -> dict:
	news: dict = {}
	if body.name is not None:
		news["name"] = _name(body.name, 16)
		if news["name"] is None:
			raise GameError("bad_name")
	if body.look is not None:
		owned = {i["item"] for i in await _items(player) if i["kind"] == "wear"}
		news["look"] = catalog.clean_look(body.look, owned)
		if news["look"] is None:
			raise GameError("not_owned")
	if news:
		await store.run(store.table("profiles").update(news).eq("id", player))
		await hub.tell_about(player, **news)
	return news


# ---- worlds ------------------------------------------------------------------------------------

def _card(world: dict, player: str) -> dict:
	mine = world["owner_id"] == player
	card = {key: world[key] for key in ("id", "name", "seed", "market_x", "market_z", "is_open")}
	return card | {"mine": mine, "online": len(hub.online(world["id"])), "most": config.MAX_PLAYERS_PER_WORLD}


async def _member(world: str, player: str) -> dict:
	found = await store.one(store.table("world_members").select("banned, worlds(*)").eq("world_id", world).eq("player_id", player))
	if found is None:
		raise GameError("not_member")
	if found["banned"]:
		raise GameError("removed")
	return found["worlds"]


async def _owned(world: uuid.UUID, player: str) -> dict:
	found = await _member(str(world), player)
	if found["owner_id"] != player:
		raise GameError("not_owner")
	return found


@app.get("/worlds")
async def worlds(player: Player) -> dict:
	"""The worlds the player belongs to, and open ones they could join."""
	joined, open_ = await asyncio.gather(
		store.run(store.table("world_members").select("banned, worlds(*)").eq("player_id", player).order("last_seen", desc=True)),
		store.run(store.table("worlds").select("*").eq("is_open", True).order("created_at", desc=True).limit(40)))
	known = {m["worlds"]["id"] for m in joined}
	others = [_card(w, player) for w in open_ if w["id"] not in known]
	return {
		"mine": [_card(m["worlds"], player) for m in joined if not m["banned"]],
		"open": sorted(others, key=lambda w: -w["online"])[:20],
	}


class NewWorld(BaseModel):
	name: str
	is_open: bool = False


def _market_spot() -> tuple[int, int]:
	"""Somewhere in the south, on either side of the river. The game grows the island around it."""
	x = 80 + secrets.randbelow(100)
	z = 285 + secrets.randbelow(int(math.sqrt(345**2 - x**2)) - 285 + 1)
	return x * secrets.choice((-1, 1)), z


@app.post("/worlds")
async def create_world(body: NewWorld, player: Player) -> dict:
	name = _name(body.name, 24)
	if name is None:
		raise GameError("bad_world_name")
	market_x, market_z = _market_spot()
	made = await store.call("create_world", player=player, name=name, open=body.is_open,
		seed=1 + secrets.randbelow(2**31 - 2), market_x=market_x, market_z=market_z, code=_code(8), price=config.WORLD_PRICE)
	return _card(made, player)


class Join(BaseModel):
	world: uuid.UUID | None = None
	code: str | None = Field(None, max_length=20)


@app.post("/worlds/join")
async def join(body: Join, player: Player) -> dict:
	"""Goes to a world: one the player is part of, an open one, or any one with its invite code."""
	query = store.table("worlds").select("*")
	if body.code:
		code = "".join(c for c in body.code.upper() if c.isalnum())
		world = await store.one(query.eq("invite_code", code))
	elif body.world:
		world = await store.one(query.eq("id", str(body.world)))
	else:
		raise GameError("bad_request")
	if world is None:
		raise GameError("no_world")
	member = await store.one(store.table("world_members").select("banned").eq("world_id", world["id"]).eq("player_id", player))
	if member and member["banned"]:
		raise GameError("removed")
	if not member:
		if not body.code and not world["is_open"]:
			raise GameError("not_member")
		await store.run(store.table("world_members").upsert(
			{"world_id": world["id"], "player_id": player}, on_conflict="world_id,player_id", ignore_duplicates=True))
	await store.run(store.table("profiles").update({"current_world": world["id"]}).eq("id", player))
	return _card(world, player)


@app.get("/worlds/{world}")
async def world_details(world: uuid.UUID, player: Player) -> dict:
	found = await _member(str(world), player)
	members = await store.run(store.table("world_members").select("player_id, profiles(name)")
		.eq("world_id", str(world)).eq("banned", False).order("joined_at"))
	here = hub.online(str(world))
	return _card(found, player) | {"invite_code": found["invite_code"], "members": [
		{"id": m["player_id"], "name": m["profiles"]["name"], "online": m["player_id"] in here,
			"owner": m["player_id"] == found["owner_id"]} for m in members]}


class WorldChange(BaseModel):
	is_open: bool


@app.patch("/worlds/{world}")
async def change_world(world: uuid.UUID, body: WorldChange, player: Player) -> dict:
	found = await _owned(world, player)
	await store.run(store.table("worlds").update({"is_open": body.is_open}).eq("id", str(world)))
	return _card(found | {"is_open": body.is_open}, player)


@app.post("/worlds/{world}/new-code")
async def new_code(world: uuid.UUID, player: Player) -> dict:
	"""A fresh invite code. The old one stops working."""
	await _owned(world, player)
	code = _code(8)
	await store.run(store.table("worlds").update({"invite_code": code}).eq("id", str(world)))
	return {"invite_code": code}


@app.delete("/worlds/{world}/members/{who}")
async def remove_member(world: uuid.UUID, who: uuid.UUID, player: Player) -> dict:
	"""Leaves a world, or as its owner puts somebody else out for good."""
	leaving = str(who) == player
	found = await (_member(str(world), player) if leaving else _owned(world, player))
	if str(who) == found["owner_id"]:
		raise GameError("owner_stays")
	members = store.table("world_members")
	query = members.delete() if leaving else members.update({"banned": True})
	await store.run(query.eq("world_id", str(world)).eq("player_id", str(who)))
	await store.run(store.table("profiles").update({"current_world": None}).eq("id", str(who)).eq("current_world", str(world)))
	await hub.remove(str(who), str(world), "not_member" if leaving else "removed")
	return {}


# ---- fishing, bag and market -------------------------------------------------------------------

class Catch(BaseModel):
	fish: str
	grams: int


@app.post("/inventory/catch")
async def catch(body: Catch, player: Player) -> dict:
	if hub.seat_of(player) is None:
		raise GameError("not_playing")
	if body.fish not in catalog.FISH:
		raise GameError("bad_catch")
	light, heavy, _ = catalog.FISH[body.fish]
	if not light <= body.grams <= heavy:
		raise GameError("bad_catch")
	made = await store.call("catch_fish", player=player, item=body.fish, grams=body.grams,
		value=catalog.fish_value(body.fish, body.grams), room=config.BAG_SLOTS, every=config.CATCH_SECONDS)
	return {key: made[key] for key in ("id", "kind", "item", "grams", "value")}


@app.delete("/inventory/{item}")
async def throw_away(item: int, player: Player) -> dict:
	await store.run(store.table("items").delete().eq("id", item).eq("player_id", player).eq("kind", "fish"))
	return {}


class Buy(BaseModel):
	item: str


@app.post("/market/buy")
async def buy(body: Buy, player: Player) -> dict:
	if not hub.in_market(player):
		raise GameError("not_in_market")
	if body.item not in catalog.SHOP:
		raise GameError("no_item")
	money = await store.call("buy_item", player=player, item=body.item, price=catalog.SHOP[body.item][1])
	return {"money": money, "items": await _items(player)}


class Sell(BaseModel):
	ticket: uuid.UUID | None = None


@app.post("/market/sell")
async def sell(body: Sell, player: Player) -> dict:
	if not hub.in_market(player):
		raise GameError("not_in_market")
	ticket = str(body.ticket) if body.ticket else None
	return await store.call("sell_goods", player=player, ticket=ticket, bonus=config.AD_BONUS_PERCENT)


# ---- adverts -----------------------------------------------------------------------------------

@app.post("/ads/start")
async def start_ad(player: Player) -> dict:
	ticket = await store.call("start_ad", player=player, limit=config.AD_DAILY_LIMIT)
	return {"ticket": ticket, "mode": config.ADS_MODE, "unit": config.ADMOB_REWARDED_UNIT_ID,
		"seconds": config.TEST_AD_SECONDS}


@app.post("/ads/{ticket}/test-finish")
async def finish_test_ad(ticket: uuid.UUID, player: Player) -> dict:
	"""The end of the stand-in advert. Does nothing once ADS_MODE is admob."""
	found = await store.one(store.table("ad_tickets").select("created_at").eq("id", str(ticket)).eq("player_id", player))
	if config.ADS_MODE != "test" or found is None:
		raise GameError("ad_not_finished")
	age = datetime.now(timezone.utc) - datetime.fromisoformat(found["created_at"])
	if age.total_seconds() < config.TEST_AD_SECONDS - 0.5:
		raise GameError("ad_not_finished")
	await store.call("earn_ticket", ticket=str(ticket), transaction=f"test-{ticket}")
	return {}


@app.get("/ads/ssv")
async def google_says(request: Request) -> Response:
	"""Google calls this address when somebody has watched an advert to the end."""
	try:
		values = await ads.checked(request.scope["query_string"].decode())
	except httpx.HTTPError as error:
		log.error("cannot fetch Google's keys: %r", error)
		return Response(status_code=503)
	if values is None:
		return Response(status_code=403)
	try:
		ticket = str(uuid.UUID(values.get("custom_data", "")))
	except ValueError:
		return Response()  # the "Verify URL" button in AdMob sends no ticket
	if config.ADMOB_REWARDED_UNIT_ID.endswith("/" + values.get("ad_unit", "?")):
		await store.call("earn_ticket", ticket=ticket, transaction=values.get("transaction_id") or ticket)
	return Response()


@app.websocket("/play")
async def play(socket: WebSocket) -> None:
	await hub.play(socket)
