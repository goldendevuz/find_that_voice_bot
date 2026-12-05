"""Guess a speaker's gender from the pitch of their voice.

shortcut: pitch only (below about 165 Hz reads as male); children and unusual
voices are misread, so the owner can always regenerate with the other voice.
"""

import numpy as np

MALE, FEMALE, UNKNOWN = "m", "f", ""
THRESHOLD_HZ = 165
LOWEST_HZ, HIGHEST_HZ = 70, 350
# Fewer voiced frames than this (0.3 s) is too little to judge.
MIN_VOICED = 15


def pitches(samples: np.ndarray, rate: int) -> list[float]:
    size, hop = int(0.04 * rate), int(0.02 * rate)
    shortest, longest = rate // HIGHEST_HZ, rate // LOWEST_HZ
    frames = [samples[i : i + size] for i in range(0, len(samples) - size, hop)]
    if not frames:
        return []
    loud = 0.25 * np.percentile([np.sqrt(np.mean(f**2)) for f in frames], 90)
    found = []
    for frame in frames:
        frame = frame - frame.mean()
        if np.sqrt(np.mean(frame**2)) <= max(loud, 1e-4):
            continue
        spectrum = np.fft.rfft(frame, 2 * size)
        correlation = np.fft.irfft(spectrum * np.conj(spectrum))[: longest + 2]
        if correlation[0] <= 0:
            continue
        # Normalised for the shrinking overlap, so long lags are not penalised.
        correlation = correlation / correlation[0] / (1 - np.arange(len(correlation)) / size)
        window = correlation[shortest : longest + 1]
        peaks = [
            i for i in range(shortest, longest + 1)
            if correlation[i] >= correlation[i - 1] and correlation[i] >= correlation[i + 1]
        ]
        if not peaks or window.max() < 0.5:
            continue
        # The first strong peak is the period; later ones are its multiples.
        best = next(i for i in peaks if correlation[i] >= 0.85 * window.max())
        found.append(rate / best)
    return found


def gender_of(samples: np.ndarray, rate: int = 16000) -> str:
    voiced = pitches(np.asarray(samples, dtype=np.float64), rate)
    if len(voiced) < MIN_VOICED:
        return UNKNOWN
    return MALE if np.median(voiced) < THRESHOLD_HZ else FEMALE
