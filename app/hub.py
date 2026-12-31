"""Who is playing where: positions, changes to the world and voice, passed between friends live.

This lives in memory, so run the server as one process.
"""

import asyncio
import json
import logging
import re
import time

from fastapi import WebSocket, WebSocketDisconnect

from . import config, store
from .errors import MESSAGES, GameError

log = logging.getLogger("farm")
STATE_KEY = re.compile(r"door:\d{1,2}")   # the things in a world players can change
VOICE_FRAME = 1200                        # bytes
VOICE_PER_SECOND = 14000                  # bytes; the game sends about 8300
VOICE_REACH = 22.0                        # metres; the game fades voices out at 18
CHAT_LENGTH = 120
CHAT_BURST = 5                            # messages at once, then one every two seconds
FISH_KEY = re.compile(r"-?\d{1,3}_-?\d{1,3}_\d{1,2}|boot")
FISH_PHASES = {"cast", "wait", "lure", "fight", "jump", "ground", "hold"}
RESTOCK = 450                             # seconds until a caught fish is grown again


class Seat:
	"""One connected player."""

	def __init__(self, socket: WebSocket, player: str, name: str, look: dict, number: int):
		self.socket = socket
		self.player = player
		self.name = name
		self.look = look
		self.number = number      # short id used on the wire
		self.move: list | None = None
		self.saved: list | None = None
		self.fish: dict | None = None   # their line and hooked fish, as the game describes it
		self.chat_left = float(CHAT_BURST)
		self.chat_at = time.monotonic()
		self._voice_left = float(VOICE_PER_SECOND)
		self._voice_at = time.monotonic()

	def may_talk(self, size: int) -> bool:
		now = time.monotonic()
		self._voice_left = min(self._voice_left + (now - self._voice_at) * VOICE_PER_SECOND, VOICE_PER_SECOND)
		self._voice_at = now
		if size > VOICE_FRAME or size > self._voice_left:
			return False
		self._voice_left -= size
		return True

	def card(self) -> dict:
		return {"n": self.number, "id": self.player, "name": self.name, "look": self.look, "m": self.move, "f": self.fish}


class Room:
	def __init__(self, world: dict):
		self.world = world
		self.state: dict = world["state"]
		self.seats: dict[str, Seat] = {}


rooms: dict[str, Room] = {}
_where: dict[str, str] = {}     # player -> world


def seat_of(player: str) -> tuple[Room, Seat] | None:
	room = rooms.get(_where.get(player, ""))
	return (room, room.seats[player]) if room else None


def online(world: str) -> set[str]:
	return set(rooms[world].seats) if world in rooms else set()


def in_market(player: str) -> bool:
	"""Is the player inside the walls of the trading post of the world they are in?"""
	found = seat_of(player)
	if not found or not found[1].move:
		return False
	x, _, z = found[1].move[:3]
	world = found[0].world
	return abs(x - world["market_x"]) < 9.0 and abs(z - world["market_z"]) < 4.5


async def _send(seat: Seat, message: str | bytes) -> None:
	try:
		# somebody on a dead connection must not hold up the others
		async with asyncio.timeout(3):
			if isinstance(message, bytes):
				await seat.socket.send_bytes(message)
			else:
				await seat.socket.send_text(message)
	except (WebSocketDisconnect, RuntimeError, TimeoutError, OSError):
		pass  # the reading side notices and cleans up


async def tell(room: Room, message: dict | bytes, but: str = "") -> None:
	data = message if isinstance(message, bytes) else json.dumps(message, separators=(",", ":"))
	await asyncio.gather(*[_send(s, data) for s in list(room.seats.values()) if s.player != but])


async def tell_about(player: str, **news) -> None:
	"""Tells the others in the world that a player's name or look changed."""
	found = seat_of(player)
	if found:
		for key, value in news.items():
			setattr(found[1], key, value)
		await tell(found[0], {"t": "who", "n": found[1].number, **news}, but=player)


async def remove(player: str, world: str, why: str) -> None:
	room = rooms.get(world)
	if room and player in room.seats:
		await _close(room.seats[player].socket, why)


async def _close(socket: WebSocket, why: str) -> None:
	try:
		await socket.send_text(json.dumps({"t": "bye", "error": why, "message": MESSAGES[why][1]}))
		await socket.close(4000, MESSAGES[why][1])
	except (WebSocketDisconnect, RuntimeError, OSError):
		pass


def _clean_move(m: object) -> list | None:
	"""[x, y, z, turn, speed, on floor, swimming, fishing pose, held tool]"""
	if not isinstance(m, list) or len(m) != 9 or not all(isinstance(v, (int, float)) for v in m[:7]):
		return None
	if not all(-2000 < v < 2000 for v in m[:7]) or not all(isinstance(v, str) and len(v) < 20 for v in m[7:]):
		return None
	return m


def _clean_fish(v: object) -> dict | None:
	"""{a: phase, t, h, e, o: places, f: fish key, s: species, g: grams, p: progress, x: not hungry}"""
	if not isinstance(v, dict) or v.get("a") not in FISH_PHASES or len(json.dumps(v)) > 400:
		return None
	number = lambda n: isinstance(n, (int, float)) and -1e11 < n < 1e11
	key = v.get("f", "")
	if not isinstance(key, str) or (key and not FISH_KEY.fullmatch(key)):
		return None
	if not all(number(v.get(k, 0)) for k in ("t", "g", "p")):
		return None
	for k in ("h", "e", "o"):
		if k in v and not (isinstance(v[k], list) and len(v[k]) == 3 and all(map(number, v[k]))):
			return None
	# each part of the catch comes with what is needed to draw it
	needed = {"t", "h"} | ({"f", "s", "g"} if v["a"] not in ("cast", "wait") else set())
	needed |= {"e", "p"} if v["a"] == "fight" else set()
	needed |= {"e", "o"} if v["a"] == "jump" else set()
	needed |= {"o"} if v["a"] == "ground" else set()
	if not needed <= v.keys() or not isinstance(v.get("s", ""), str):
		return None
	return v


async def _fish(room: Room, seat: Seat, message: dict) -> None:
	value = message.get("v")
	if value == {}:
		had = seat.fish or {}
		seat.fish = None
		await tell(room, {"t": "fish", "n": seat.number, "v": {}}, but=seat.player)
		kept = message.get("kept")
		# only the fish that was actually on this player's line can be taken out of the water
		if kept and kept == had.get("f") and FISH_KEY.fullmatch(kept):
			now = time.time()
			gone = {k: t for k, t in room.state.get("gone", {}).items() if now - t < RESTOCK}
			gone[kept] = now
			room.state["gone"] = gone
			await tell(room, {"t": "gone", "f": kept, "at": now})
			try:
				await store.call("set_world_state", world=room.world["id"], change={"gone": gone})
			except GameError:
				pass  # logged; the fish stays away until the room empties
		return
	value = _clean_fish(value)
	if value is None:
		return
	key = value.get("f", "")
	# two anglers cannot have the same fish: the first one keeps it
	if key and key != "boot" and any(s is not seat and s.fish and s.fish.get("f") == key for s in room.seats.values()):
		await _send(seat, json.dumps({"t": "fish_taken", "f": key}))
		return
	seat.fish = value
	await tell(room, {"t": "fish", "n": seat.number, "v": value}, but=seat.player)


def _near(a: Seat, b: Seat) -> bool:
	if not a.move or not b.move:
		return False
	return sum((float(a.move[i]) - float(b.move[i])) ** 2 for i in range(3)) <= VOICE_REACH ** 2


async def _voice(room: Room, seat: Seat, data: bytes) -> None:
	"""A voice goes only to those standing near enough to hear it."""
	await asyncio.gather(*[_send(s, data) for s in list(room.seats.values()) if s is not seat and _near(seat, s)])


async def _chat(room: Room, seat: Seat, message: dict) -> None:
	"""A line of writing for everybody on the farm, the writer too. Nothing is kept."""
	text = message.get("text")
	if not isinstance(text, str):
		return
	text = " ".join("".join(c for c in text[:500] if c.isprintable() or c.isspace()).split())[:CHAT_LENGTH]
	now = time.monotonic()
	seat.chat_left = min(float(CHAT_BURST), seat.chat_left + (now - seat.chat_at) / 2.0)
	seat.chat_at = now
	if not text or seat.chat_left < 1.0:
		return
	seat.chat_left -= 1.0
	await tell(room, {"t": "chat", "n": seat.number, "name": seat.name, "text": text})


async def _save_place(room: Room, seat: Seat) -> None:
	if seat.move is None or seat.saved == seat.move[:4]:
		return
	seat.saved = seat.move[:4]
	await store.run(store.table("world_members").update({"place": seat.saved, "last_seen": "now()"})
		.eq("world_id", room.world["id"]).eq("player_id", seat.player))


async def save_places_forever() -> None:
	while True:
		await asyncio.sleep(30)
		for room in list(rooms.values()):
			for seat in list(room.seats.values()):
				try:
					await _save_place(room, seat)
				except GameError:
					pass  # already logged; the next round tries again


async def _enter(socket: WebSocket) -> tuple[Room, Seat]:
	async with asyncio.timeout(15):
		hello = json.loads(await socket.receive_text())
	if not isinstance(hello, dict):
		raise GameError("bad_request")
	player = await store.player_of(str(hello.get("token", "")))
	world_id = str(hello.get("world", ""))
	member = await store.one(store.table("world_members").select("*, worlds(*), profiles(name, look)")
		.eq("world_id", world_id).eq("player_id", player))
	if member is None:
		raise GameError("not_member")
	if member["banned"]:
		raise GameError("removed")
	# the same player on a second phone takes over from the first
	before = seat_of(player)
	if before:
		await _leave(before[0], before[1])
		await _close(before[1].socket, "elsewhere")
	room = rooms.setdefault(world_id, Room(member["worlds"]))
	if len(room.seats) >= config.MAX_PLAYERS_PER_WORLD:
		raise GameError("world_full")
	used = {s.number for s in room.seats.values()}
	number = next(n for n in range(1, 256) if n not in used)
	seat = Seat(socket, player, member["profiles"]["name"], member["profiles"]["look"], number)
	others = [s.card() for s in room.seats.values()]
	room.seats[player] = seat
	_where[player] = world_id
	await _send(seat, json.dumps({"t": "welcome", "n": number, "players": others, "state": room.state,
		"place": member["place"], "time": time.time()}))
	await tell(room, {"t": "join", "player": seat.card()}, but=player)
	return room, seat


async def _leave(room: Room, seat: Seat) -> None:
	if room.seats.get(seat.player) is not seat:
		return  # somebody newer sits here
	del room.seats[seat.player]
	_where.pop(seat.player, None)
	if not room.seats:
		rooms.pop(room.world["id"], None)
	await tell(room, {"t": "leave", "n": seat.number})
	try:
		await _save_place(room, seat)
	except GameError:
		pass


async def play(socket: WebSocket) -> None:
	await socket.accept()
	try:
		room, seat = await _enter(socket)
	except GameError as error:
		return await _close(socket, error.code)
	except (ValueError, KeyError, TimeoutError):
		return await _close(socket, "bad_request")
	except WebSocketDisconnect:
		return
	try:
		while True:
			got = await socket.receive()
			if got["type"] == "websocket.disconnect":
				break
			if got.get("bytes"):
				if seat.may_talk(len(got["bytes"])):
					await _voice(room, seat, bytes([seat.number]) + got["bytes"])
				continue
			try:
				message = json.loads(got.get("text") or "")
			except ValueError:
				continue
			if isinstance(message, dict):
				await _hear(room, seat, message)
	except (WebSocketDisconnect, RuntimeError):
		pass
	finally:
		await _leave(room, seat)


async def _hear(room: Room, seat: Seat, message: dict) -> None:
	kind = message.get("t")
	if kind == "m":
		move = _clean_move(message.get("m"))
		if move:
			seat.move = move
			await tell(room, {"t": "m", "n": seat.number, "m": move}, but=seat.player)
	elif kind == "chat":
		await _chat(room, seat, message)
	elif kind == "fish":
		await _fish(room, seat, message)
	elif kind == "state":
		key, value = str(message.get("k")), message.get("v")
		if STATE_KEY.fullmatch(key) and isinstance(value, bool):
			room.state[key] = value
			await tell(room, {"t": "state", "k": key, "v": value}, but=seat.player)
			try:
				await store.call("set_world_state", world=room.world["id"], change={key: value})
			except GameError:
				pass  # logged; friends still see it
