"""Checks that Google really says an advert was watched (AdMob server-side verification)."""

import base64
import time
from urllib.parse import parse_qs

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_public_key

KEYS_URL = "https://www.gstatic.com/admob/reward/verifier-keys.json"
_keys: dict[str, str] = {}
_keys_at = 0.0


async def _key(key_id: str) -> str | None:
	global _keys, _keys_at
	age = time.monotonic() - _keys_at
	# Google rotates the keys, so none is kept longer than a day
	if not _keys or age > 86000 or (key_id not in _keys and age > 60):
		async with httpx.AsyncClient(timeout=10) as web:
			answer = (await web.get(KEYS_URL)).raise_for_status().json()
		_keys = {str(k["keyId"]): k["pem"] for k in answer["keys"]}
		_keys_at = time.monotonic()
	return _keys.get(key_id)


async def checked(query: str) -> dict[str, str] | None:
	"""The values of a callback, or None if Google did not sign it."""
	content, found, _ = query.partition("&signature=")
	values = {k: v[0] for k, v in parse_qs(query).items()}
	if not found or "key_id" not in values:
		return None
	pem = await _key(values["key_id"])
	if pem is None:
		return None
	try:
		signature = values["signature"]
		signature = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
		load_pem_public_key(pem.encode()).verify(signature, content.encode(), ec.ECDSA(hashes.SHA256()))
	except (InvalidSignature, ValueError):
		return None
	return values
