"""Speech service for the bot: Uzbek speech to text, text to speech, voice gender.

Everything runs on this machine; no audio or text leaves it. Reachable only on
the compose network.
"""

import asyncio
import io
import logging
import os
from functools import lru_cache

import av
import numpy as np
from aiohttp import web
from faster_whisper import WhisperModel
from faster_whisper.audio import decode_audio
from gapiring import Gapiring

from gender import gender_of

STT_DIR = os.getenv("STT_MODEL_DIR", "/models/stt")
TTS_DIR = os.getenv("TTS_MODEL_DIR", "/models/tts")
THREADS = int(os.getenv("SPEECH_THREADS", "2"))
VOICES = ("f1", "m1")
MAX_TEXT = 1000
MAX_UPLOAD = 21 * 1024 * 1024  # a little over what a bot may download from Telegram
RATE = 16000

# One model run at a time: the machine is shared with other services.
BUSY = web.AppKey("busy", asyncio.Lock)


@lru_cache(maxsize=1)
def recogniser() -> WhisperModel:
    return WhisperModel(STT_DIR, device="cpu", compute_type="int8", cpu_threads=THREADS)


@lru_cache(maxsize=1)
def synthesiser() -> Gapiring:
    return Gapiring("large", path=TTS_DIR, threads=THREADS)


def decode(data: bytes) -> np.ndarray:
    return decode_audio(io.BytesIO(data), sampling_rate=RATE)


def transcribe(data: bytes) -> dict:
    samples = decode(data)
    # Without timestamps each 30 s window is read once. With them this model re-reads the
    # tail and invents words ("musiqa"), taking up to ten times longer.
    segments, _ = recogniser().transcribe(
        samples, language="uz", beam_size=2, temperature=[0.0, 0.4], vad_filter=True,
        condition_on_previous_text=False, without_timestamps=True,
    )
    text = " ".join(s.text.strip() for s in segments).strip()
    return {"text": text, "gender": gender_of(samples, RATE)}


def to_opus(samples: np.ndarray, rate: int) -> bytes:
    """Ogg/Opus, which Telegram shows as a voice message."""
    out = io.BytesIO()
    with av.open(out, "w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=48000, layout="mono")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=48000, frame_size=960)
        pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)[None, :]
        frame = av.AudioFrame.from_ndarray(pcm, format="s16", layout="mono")
        frame.sample_rate = rate
        for part in [*resampler.resample(frame), *resampler.resample(None)]:
            container.mux(stream.encode(part))
        container.mux(stream.encode(None))
    return out.getvalue()


def synthesise(text: str, voice: str) -> tuple[bytes, int]:
    tts = synthesiser()
    samples = tts.speak(text, voice=voice, role="assistant", manner="neutral")
    return to_opus(samples, tts.sample_rate), max(1, round(len(samples) / tts.sample_rate))


async def run(request: web.Request, work, *args):
    async with request.app[BUSY]:
        return await asyncio.to_thread(work, *args)


async def stt(request):
    data = await request.read()
    try:
        return web.json_response(await run(request, transcribe, data))
    except (av.error.FFmpegError, IndexError, ValueError):
        logging.warning("Could not read the audio", exc_info=True)
        return web.json_response({"error": "bad_audio"}, status=422)


async def gender(request):
    data = await request.read()
    try:
        return web.json_response({"gender": await run(request, lambda: gender_of(decode(data), RATE))})
    except (av.error.FFmpegError, IndexError, ValueError):
        return web.json_response({"error": "bad_audio"}, status=422)


async def tts(request):
    try:
        body = await request.json()
        text, voice = str(body["text"]).strip(), body["voice"]
    except (ValueError, KeyError, TypeError):
        return web.json_response({"error": "invalid"}, status=400)
    if not text or len(text) > MAX_TEXT or voice not in VOICES:
        return web.json_response({"error": "invalid"}, status=400)
    audio, seconds = await run(request, synthesise, text, voice)
    return web.Response(body=audio, content_type="audio/ogg", headers={"X-Duration": str(seconds)})


async def health(_request):
    return web.json_response({"ok": True})


def make_app() -> web.Application:
    app = web.Application(client_max_size=MAX_UPLOAD)
    app[BUSY] = asyncio.Lock()
    app.router.add_get("/health", health)
    app.router.add_post("/stt", stt)
    app.router.add_post("/gender", gender)
    app.router.add_post("/tts", tts)
    return app


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    web.run_app(make_app(), port=int(os.getenv("PORT", "8090")), access_log=None)
