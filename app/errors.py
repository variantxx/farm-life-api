"""Things that can go wrong, in words the game can show as they are."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

MESSAGES = {
	"sign_in": (401, "Please sign in again."),
	"bad_code": (400, "That code is wrong or too old. Please sign in again."),
	"bad_name": (400, "Names need 2 to 16 letters."),
	"bad_world_name": (400, "World names need 2 to 24 letters."),
	"no_world": (404, "That world does not exist. Check the invite code."),
	"not_member": (403, "You are not part of that world."),
	"removed": (403, "You were removed from that world."),
	"not_owner": (403, "Only the owner of the world can do that."),
	"owner_stays": (400, "This is your own world, so you cannot leave it."),
	"world_full": (409, "That world is full right now."),
	"not_playing": (409, "You are not connected to a world."),
	"elsewhere": (409, "You are now playing on another device."),
	"not_in_market": (403, "You can only trade inside the Trading Post."),
	"not_enough_money": (402, "You do not have enough money. Sell some fish first."),
	"already_owned": (409, "You already have that."),
	"not_owned": (403, "You have to buy that at the Trading Post first."),
	"no_item": (404, "The trader does not have that."),
	"bag_full": (409, "Your bag is full. Sell your fish at the Trading Post."),
	"too_fast": (429, "Not so fast."),
	"bad_catch": (400, "That is not a real catch."),
	"nothing_to_sell": (409, "You have nothing to sell."),
	"ad_not_finished": (409, "The advert has not been confirmed yet."),
	"ad_limit": (429, "No more adverts today. Come back tomorrow."),
	"bad_request": (422, "The game sent something the server did not understand."),
	"server": (502, "The farm server has a problem. Try again in a moment."),
}


class GameError(Exception):
	def __init__(self, code: str):
		super().__init__(code)
		self.code = code


def _answer(code: str) -> JSONResponse:
	status, message = MESSAGES[code]
	return JSONResponse({"error": code, "message": message}, status_code=status)


def install(app: FastAPI) -> None:
	@app.exception_handler(GameError)
	async def game_error(_: Request, error: GameError) -> JSONResponse:
		return _answer(error.code)

	@app.exception_handler(RequestValidationError)
	async def bad_request(_: Request, __: RequestValidationError) -> JSONResponse:
		return _answer("bad_request")
