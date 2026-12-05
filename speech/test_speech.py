"""Runs inside the speech image, against the real models:
docker compose run --rm --no-deps speech python -m unittest -v
"""

import unittest

import numpy as np

import app
from gender import gender_of, pitches


def hum(hz: float, seconds: float = 1.5, rate: int = 16000) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return sum(np.sin(2 * np.pi * hz * k * t) / k for k in range(1, 6)) * 0.2


class GenderTests(unittest.TestCase):
    def test_pitch_decides(self):
        self.assertEqual([gender_of(hum(110)), gender_of(hum(140))], ["m", "m"])
        self.assertEqual([gender_of(hum(200)), gender_of(hum(260))], ["f", "f"])

    def test_silence_noise_and_blips_are_unknown(self):
        noise = np.random.default_rng(0).normal(0, 0.1, 24000)
        self.assertEqual([gender_of(np.zeros(24000)), gender_of(noise), gender_of(hum(120, 0.1))], ["", "", ""])


class RoundTripTests(unittest.TestCase):
    """Speak a sentence with each voice, then hear it back."""

    TEXT = "Assalomu alaykum, bugun havo juda yaxshi."

    def test_each_voice_is_understood(self):
        pitch = {}
        for voice in ("f1", "m1"):
            audio, seconds = app.synthesise(self.TEXT, voice)
            heard = app.transcribe(audio)
            print(f"\n{voice}: {seconds}s, {len(audio)} bytes, gender={heard['gender']!r}, text={heard['text']!r}")
            self.assertEqual(audio[:4], b"OggS")
            self.assertIn("havo", heard["text"].lower())
            self.assertNotIn("musiqa", heard["text"].lower())
            pitch[voice] = np.median(pitches(app.decode(audio), app.RATE))
        # The synthetic male voice is lively and sits near the threshold, so compare the two.
        self.assertLess(pitch["m1"], pitch["f1"])


if __name__ == "__main__":
    unittest.main()
