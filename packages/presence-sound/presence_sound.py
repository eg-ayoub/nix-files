#!/usr/bin/env python3
"""Manually enabled, sparse presence sounds using local WAV files and PipeWire."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import fcntl
import json
import logging
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence

DEFAULT_VOLUME = 0.25
VOLUME_LIMIT = 1.0
DEFAULT_QUIET_START = "22:00"
DEFAULT_QUIET_END = "08:00"
DEFAULT_MIN_GAP_MINUTES = 90
DEFAULT_MAX_PER_DAY = 3
# With the 10-minute timer, this averages about two attempts per 14-hour day.
# The daily cap and minimum gap bound the actual number.
DEFAULT_PROBABILITY = 0.025
PLAYER_TIMEOUT_SECONDS = 20


@dataclasses.dataclass(frozen=True)
class Settings:
    volume: float = DEFAULT_VOLUME
    quiet_start: dt.time = dt.time(22, 0)
    quiet_end: dt.time = dt.time(8, 0)
    min_gap_minutes: int = DEFAULT_MIN_GAP_MINUTES
    max_per_day: int = DEFAULT_MAX_PER_DAY
    probability: float = DEFAULT_PROBABILITY

    def __post_init__(self) -> None:
        if not 0.0 <= self.volume <= VOLUME_LIMIT:
            raise ValueError(f"volume must be between 0 and {VOLUME_LIMIT}")
        if not 0.0 <= self.probability <= 1.0:
            raise ValueError("probability must be between 0 and 1")
        if self.min_gap_minutes < 0:
            raise ValueError("min_gap_minutes cannot be negative")
        if self.max_per_day < 0:
            raise ValueError("max_per_day cannot be negative")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            volume=float(os.environ.get("PRESENCE_SOUND_VOLUME", DEFAULT_VOLUME)),
            quiet_start=parse_time(
                os.environ.get("PRESENCE_SOUND_QUIET_START", DEFAULT_QUIET_START)
            ),
            quiet_end=parse_time(
                os.environ.get("PRESENCE_SOUND_QUIET_END", DEFAULT_QUIET_END)
            ),
            min_gap_minutes=int(
                os.environ.get("PRESENCE_SOUND_MIN_GAP_MINUTES", DEFAULT_MIN_GAP_MINUTES)
            ),
            max_per_day=int(os.environ.get("PRESENCE_SOUND_MAX_PER_DAY", DEFAULT_MAX_PER_DAY)),
            probability=float(os.environ.get("PRESENCE_SOUND_PROBABILITY", DEFAULT_PROBABILITY)),
        )


@dataclasses.dataclass(frozen=True)
class State:
    enabled: bool = False
    last_attempt: float | None = None
    day: str | None = None
    attempts: int = 0


@dataclasses.dataclass(frozen=True)
class Decision:
    play: bool
    reason: str
    clip: Path | None = None


def parse_time(value: str) -> dt.time:
    if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError(f"invalid HH:MM time: {value!r}")
    hour, minute = value.split(":")
    return dt.time(int(hour), int(minute))


def is_quiet(now: dt.datetime, settings: Settings) -> bool:
    current = now.time().replace(tzinfo=None)
    start = settings.quiet_start
    end = settings.quiet_end

    # Equal endpoints fail closed: no playback at all.
    if start == end:
        return True
    if start > end:
        return current >= start or current < end
    return start <= current < end


def default_state_dir() -> Path:
    configured = os.environ.get("PRESENCE_SOUND_STATE_DIR")
    if configured:
        return Path(configured).expanduser()
    state_home = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    return state_home.expanduser() / "presence-sound"


def list_clips(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() == ".wav"
    )


def default_clips_dir() -> Path:
    configured = os.environ.get("PRESENCE_SOUND_CLIPS")
    if configured:
        return Path(configured).expanduser()

    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    user_clips = data_home.expanduser() / "presence-sound" / "clips"
    if list_clips(user_clips):
        return user_clips

    bundled = os.environ.get("PRESENCE_SOUND_TEST_CLIPS")
    return Path(bundled).expanduser() if bundled else user_clips


def load_state(state_dir: Path) -> State:
    path = state_dir / "state.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("state is not an object")

        enabled = raw.get("enabled", False)
        last_attempt = raw.get("last_attempt")
        day = raw.get("day")
        attempts = raw.get("attempts", 0)
        if type(enabled) is not bool:
            raise ValueError("enabled is not a boolean")
        if last_attempt is not None and (
            isinstance(last_attempt, bool) or not isinstance(last_attempt, (int, float))
        ):
            raise ValueError("last_attempt is not a timestamp")
        if day is not None and not isinstance(day, str):
            raise ValueError("day is not a string")
        if type(attempts) is not int or attempts < 0:
            raise ValueError("attempts is not a non-negative integer")

        return State(
            enabled=enabled,
            last_attempt=last_attempt,
            day=day,
            attempts=attempts,
        )
    except FileNotFoundError:
        return State()
    except (OSError, ValueError, json.JSONDecodeError) as error:
        # Corrupt or unreadable state must never result in unexpected playback.
        logging.warning("Ignoring invalid state %s: %s; playback stays off", path, error)
        return State()


def save_state(state_dir: Path, state: State) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".state-", dir=state_dir, text=True)
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(dataclasses.asdict(state), handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, state_dir / "state.json")
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def state_lock(state_dir: Path):
    state_dir.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(state_dir / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "r+") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def set_enabled(state_dir: Path, enabled: bool) -> None:
    with state_lock(state_dir):
        state = load_state(state_dir)
        save_state(state_dir, dataclasses.replace(state, enabled=enabled))


def decide(
    state: State,
    clips: Sequence[Path],
    now: dt.datetime,
    settings: Settings,
    rng: random.Random,
) -> Decision:
    if not state.enabled:
        return Decision(False, "away mode is off")
    if is_quiet(now, settings):
        return Decision(False, "quiet hours")

    today = now.date().isoformat()
    attempts = state.attempts if state.day == today else 0
    if attempts >= settings.max_per_day:
        return Decision(False, "daily attempt limit reached")

    if state.last_attempt is not None:
        elapsed = now.timestamp() - state.last_attempt
        if elapsed < settings.min_gap_minutes * 60:
            return Decision(False, "minimum gap has not elapsed")

    if not clips:
        return Decision(False, "no WAV clips found")
    if rng.random() >= settings.probability:
        return Decision(False, "random skip")

    return Decision(True, "play", rng.choice(clips))


def record_attempt(state: State, now: dt.datetime) -> State:
    today = now.date().isoformat()
    attempts = state.attempts + 1 if state.day == today else 1
    return dataclasses.replace(
        state,
        last_attempt=now.timestamp(),
        day=today,
        attempts=attempts,
    )


def play_clip(clip: Path, volume: float) -> None:
    if not 0.0 <= volume <= VOLUME_LIMIT:
        raise ValueError(f"volume must be between 0 and {VOLUME_LIMIT}")
    logging.info("Playing %s at per-stream volume %.3f", clip.name, volume)
    subprocess.run(
        ["pw-play", f"--volume={volume:.3f}", str(clip.resolve())],
        check=True,
        timeout=PLAYER_TIMEOUT_SECONDS,
    )


def run_once(
    state_dir: Path,
    clips_dir: Path,
    settings: Settings,
    now: dt.datetime | None = None,
    rng: random.Random | None = None,
    player: Callable[[Path, float], None] = play_clip,
) -> str:
    now = now or dt.datetime.now().astimezone()
    rng = rng or random.Random()

    with state_lock(state_dir):
        state = load_state(state_dir)
        clips = list_clips(clips_dir) if state.enabled else []
        decision = decide(state, clips, now, settings, rng)
        if decision.play:
            # Count attempts before playback so failures cannot cause rapid retries.
            save_state(state_dir, record_attempt(state, now))

    if not decision.play:
        logging.debug("Presence sound skipped: %s", decision.reason)
        return decision.reason

    assert decision.clip is not None
    try:
        player(decision.clip, settings.volume)
    except (OSError, subprocess.SubprocessError) as error:
        logging.error("Presence sound playback failed for %s: %s", decision.clip, error)
        return "playback failed"

    logging.info("Presence sound finished: %s", decision.clip.name)
    return "played"


def run_systemctl(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["systemctl", "--user", *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


def change_away(state_dir: Path, enabled: bool) -> int:
    # Save the flag first: even if systemctl fails, off must remain fail-safe.
    set_enabled(state_dir, enabled)
    if enabled:
        result = run_systemctl("start", "presence-sound.timer")
    else:
        result = run_systemctl("stop", "presence-sound.service", "presence-sound.timer")

    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        message = f"Away mode {'on' if enabled else 'off'} was saved, but systemctl failed"
        print(f"{message}: {detail}" if detail else message, file=sys.stderr)
        return 1

    if enabled:
        print("Away mode on; the timer is running. Quiet hours and playback limits still apply.")
    else:
        print("Away mode off; playback is disabled and the setting survives reboots.")
    return 0


def test_playback(clips_dir: Path, settings: Settings, clip: Path | None = None) -> None:
    if clip is None:
        clips = list_clips(clips_dir)
        if not clips:
            raise ValueError(f"no WAV clips found in {clips_dir}")
        clip = random.Random().choice(clips)
    if clip.suffix.lower() != ".wav" or not clip.is_file():
        raise ValueError(f"test clip is not a readable WAV file: {clip}")

    # Explicit manual test: bypass the schedule, but never the volume cap.
    play_clip(clip, settings.volume)
    print(f"Played test clip: {clip}")


def print_status(state_dir: Path, clips_dir: Path, settings: Settings) -> None:
    state = load_state(state_dir)
    clips = list_clips(clips_dir)
    now = dt.datetime.now().astimezone()
    attempts = state.attempts if state.day == now.date().isoformat() else 0

    try:
        result = run_systemctl("is-active", "presence-sound.timer")
        timer = result.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError) as error:
        timer = f"unknown ({error})"

    if state.last_attempt is None:
        last_attempt = "never"
    else:
        last_attempt = (
            dt.datetime.fromtimestamp(state.last_attempt, tz=dt.timezone.utc)
            .astimezone()
            .isoformat(timespec="seconds")
        )

    print(f"Away mode: {'on' if state.enabled else 'off'}")
    print(f"Timer: {timer}")
    print(f"Clips: {clips_dir} ({len(clips)} WAV files)")
    print(f"Attempts today: {attempts}/{settings.max_per_day}")
    print(f"Last attempt: {last_attempt}")
    print(
        f"Quiet hours: {settings.quiet_start.strftime('%H:%M')}-"
        f"{settings.quiet_end.strftime('%H:%M')} local time"
    )
    print(f"Per-stream volume: {settings.volume:.3f} (hard maximum {VOLUME_LIMIT:.3f})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="presence-sound",
        description="Sparse local presence sounds, manually enabled and off by default.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="run one scheduler check (used by the user timer)")
    commands.add_parser("on", help="enable away mode and start the user timer")
    commands.add_parser("off", help="disable away mode and stop playback immediately")
    commands.add_parser("status", help="show away mode, timer, clips, and playback limits")
    test = commands.add_parser("test", help="play one explicit test clip, bypassing the schedule")
    test.add_argument("--clip", type=Path, help="play this WAV file instead of a random clip")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    level = getattr(
        logging,
        os.environ.get("PRESENCE_SOUND_LOG_LEVEL", "INFO").upper(),
        logging.INFO,
    )
    logging.basicConfig(level=level, format="%(levelname)s: %(message)s")
    state_dir = default_state_dir()

    if args.command in {"on", "off"}:
        try:
            return change_away(state_dir, args.command == "on")
        except (OSError, subprocess.SubprocessError) as error:
            logging.error("Could not update away mode: %s", error)
            return 1

    try:
        settings = Settings.from_env()
        clips_dir = default_clips_dir()
        if args.command == "run":
            result = run_once(state_dir, clips_dir, settings)
            return 1 if result in {"no WAV clips found", "playback failed"} else 0
        if args.command == "test":
            clip = args.clip.expanduser() if args.clip else None
            test_playback(clips_dir, settings, clip)
            return 0
        if args.command == "status":
            print_status(state_dir, clips_dir, settings)
            return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        logging.error("%s", error)
        return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
