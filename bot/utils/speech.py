"""Client of the speech service (see speech/)."""

import os

import aiohttp

# Empty hides every speech feature.
SPEECH_URL = os.getenv("SPEECH_URL", "").rstrip("/")
# A queued ten minute recording takes a while on two CPU threads.
TIMEOUT = aiohttp.ClientTimeout(total=900)


class Unavailable(Exception):
    """The service is off or failing; worth trying again later."""


class BadAudio(Exception):
    """This file cannot be read; trying again will not help."""


def enabled() -> bool:
    return bool(SPEECH_URL)


async def _post(path: str, **kwargs) -> tuple[bytes, dict]:
    if not enabled():
        raise Unavailable
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.post(SPEECH_URL + path, **kwargs) as response:
                if response.status == 422:
                    raise BadAudio
                if response.status != 200:
                    raise Unavailable(f"{path}: {response.status}")
                return await response.read(), dict(response.headers)
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise Unavailable(str(exc)) from exc


async def transcribe(audio: bytes) -> dict:
    import json

    body, _ = await _post("/stt", data=audio)
    return json.loads(body)


async def gender(audio: bytes) -> str:
    import json

    body, _ = await _post("/gender", data=audio)
    return json.loads(body)["gender"]


async def synthesize(text: str, voice: str) -> tuple[bytes, int]:
    body, headers = await _post("/tts", json={"text": text, "voice": voice})
    return body, int(headers.get("X-Duration", 0))
