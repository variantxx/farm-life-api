"""Starts the server: python run.py"""

import uvicorn

from app import config

if __name__ == "__main__":
	# one worker only: friends in the same world have to meet in the same process
	uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, workers=1, proxy_headers=True, ws_max_size=65536,
		# a phone showing an advert does not answer for a while
		ws_ping_interval=20, ws_ping_timeout=75)
