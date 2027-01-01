#!/usr/bin/env python3
"""Generate short, deterministic, low-level WAV test clips with the stdlib."""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import random
import sys
import wave

RATE = 22050


def normalize(samples: list[int], peak: int) -> list[int]:
    highest = max((abs(sample) for sample in samples), default=0)
    if highest == 0:
        return samples
    return [int(sample * peak / highest) for sample in samples]


def fade_edges(samples: list[int], milliseconds: int = 5) -> list[int]:
    count = min(int(RATE * milliseconds / 1000), len(samples) // 2)
    for index in range(count):
        factor = index / count
        samples[index] = int(samples[index] * factor)
        samples[-1 - index] = int(samples[-1 - index] * factor)
    return samples


def keyboard() -> list[int]:
    rng = random.Random(1001)
    samples = [0] * int(RATE * 1.4)
    for start_seconds in (0.04, 0.17, 0.31, 0.55, 0.71, 1.02):
        start = int(start_seconds * RATE)
        length = int(0.035 * RATE)
        for offset in range(length):
            if start + offset >= len(samples):
                break
            envelope = math.exp(-offset / (0.006 * RATE))
            samples[start + offset] += int(rng.uniform(-1, 1) * 6000 * envelope)
    return fade_edges(normalize(samples, 6500))


def drawer() -> list[int]:
    rng = random.Random(2002)
    samples = []
    filtered = 0.0
    for index in range(int(RATE * 0.45)):
        filtered += 0.08 * (rng.uniform(-1, 1) - filtered)
        seconds = index / RATE
        envelope = min(1.0, seconds / 0.008) * math.exp(-seconds * 9)
        samples.append(int(filtered * envelope * 20000))
    return fade_edges(normalize(samples, 7000))


def cup() -> list[int]:
    samples = []
    for index in range(int(RATE * 0.55)):
        seconds = index / RATE
        envelope = min(1.0, seconds / 0.003) * math.exp(-seconds * 7)
        value = math.sin(2 * math.pi * 1650 * seconds)
        value += 0.5 * math.sin(2 * math.pi * 2475 * seconds)
        samples.append(int(value * envelope * 5000))
    return fade_edges(normalize(samples, 6000))


def write_wav(path: Path, samples: list[int]) -> None:
    pcm = array("h", samples)
    if sys.byteorder != "little":
        pcm.byteswap()
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(RATE)
        output.writeframes(pcm.tobytes())


def generate(output_dir: Path) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    clips = {
        "keyboard.wav": keyboard(),
        "drawer.wav": drawer(),
        "cup.wav": cup(),
    }
    paths = []
    for name, samples in clips.items():
        path = output_dir / name
        write_wav(path, samples)
        paths.append(path)
    return paths


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: generate_test_clips.py OUTPUT_DIRECTORY")
    for path in generate(Path(sys.argv[1])):
        print(path)


if __name__ == "__main__":
    main()
