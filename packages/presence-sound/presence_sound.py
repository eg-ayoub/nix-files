#!/usr/bin/env python3
"""Manually enabled presence-sound clusters using local WAV files and PipeWire."""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence

# Day and alarm volume; legacy name retained for compatibility.
DEFAULT_VOLUME = 1.0
DEFAULT_NIGHT_VOLUME = 0.5
VOLUME_LIMIT = 1.0
DEFAULT_QUIET_START = "00:00"
DEFAULT_QUIET_END = "08:00"
DEFAULT_MIN_CLUSTER_SIZE = 2
DEFAULT_MAX_CLUSTER_SIZE = 4
DEFAULT_MIN_CLIP_GAP_SECONDS = 20.0
DEFAULT_MAX_CLIP_GAP_SECONDS = 90.0
MAX_CLUSTER_SIZE = 4
CLIP_GAP_LIMIT_SECONDS = 120.0
# Ten-minute timer checks reach every target in this range before hour end.
HOUR_MINUTE_SLOTS = 50
PLAYER_TIMEOUT_SECONDS = 20
DEFAULT_CAMERA_DEVICE = "/dev/video0"
CAMERA_HOST = "127.0.0.1"
CAMERA_PORT = 8080


@dataclasses.dataclass(frozen=True)
class Settings:
    volume: float = DEFAULT_VOLUME
    night_volume: float = DEFAULT_NIGHT_VOLUME
    quiet_start: dt.time = dt.time(0, 0)
    quiet_end: dt.time = dt.time(8, 0)
    min_cluster_size: int = DEFAULT_MIN_CLUSTER_SIZE
    max_cluster_size: int = DEFAULT_MAX_CLUSTER_SIZE
    min_clip_gap_seconds: float = DEFAULT_MIN_CLIP_GAP_SECONDS
    max_clip_gap_seconds: float = DEFAULT_MAX_CLIP_GAP_SECONDS

    @property
    def day_volume(self) -> float:
        return self.volume

    @property
    def night_start(self) -> dt.time:
        return self.quiet_start

    @property
    def night_end(self) -> dt.time:
        return self.quiet_end

    def __post_init__(self) -> None:
        if not 0.0 <= self.day_volume <= VOLUME_LIMIT:
            raise ValueError(f"day volume must be between 0 and {VOLUME_LIMIT}")
        if not 0.0 <= self.night_volume <= VOLUME_LIMIT:
            raise ValueError(f"night volume must be between 0 and {VOLUME_LIMIT}")
        if self.night_start == self.night_end:
            raise ValueError("night start and end must differ")
        if not 1 <= self.min_cluster_size <= self.max_cluster_size <= MAX_CLUSTER_SIZE:
            raise ValueError(
                "cluster sizes must satisfy "
                f"1 <= min <= max <= {MAX_CLUSTER_SIZE}"
            )
        if not (
            0.0
            <= self.min_clip_gap_seconds
            <= self.max_clip_gap_seconds
            <= CLIP_GAP_LIMIT_SECONDS
        ):
            raise ValueError(
                "clip gaps must satisfy "
                f"0 <= min <= max <= {CLIP_GAP_LIMIT_SECONDS}"
            )

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            volume=float(
                os.environ.get(
                    "PRESENCE_SOUND_DAY_VOLUME",
                    os.environ.get("PRESENCE_SOUND_VOLUME", DEFAULT_VOLUME),
                )
            ),
            night_volume=float(
                os.environ.get("PRESENCE_SOUND_NIGHT_VOLUME", DEFAULT_NIGHT_VOLUME)
            ),
            quiet_start=parse_time(
                os.environ.get(
                    "PRESENCE_SOUND_NIGHT_START",
                    os.environ.get("PRESENCE_SOUND_QUIET_START", DEFAULT_QUIET_START),
                )
            ),
            quiet_end=parse_time(
                os.environ.get(
                    "PRESENCE_SOUND_NIGHT_END",
                    os.environ.get("PRESENCE_SOUND_QUIET_END", DEFAULT_QUIET_END),
                )
            ),
            min_cluster_size=int(
                os.environ.get("PRESENCE_SOUND_MIN_CLUSTER_SIZE", DEFAULT_MIN_CLUSTER_SIZE)
            ),
            max_cluster_size=int(
                os.environ.get("PRESENCE_SOUND_MAX_CLUSTER_SIZE", DEFAULT_MAX_CLUSTER_SIZE)
            ),
            min_clip_gap_seconds=float(
                os.environ.get(
                    "PRESENCE_SOUND_MIN_CLIP_GAP_SECONDS", DEFAULT_MIN_CLIP_GAP_SECONDS
                )
            ),
            max_clip_gap_seconds=float(
                os.environ.get(
                    "PRESENCE_SOUND_MAX_CLIP_GAP_SECONDS", DEFAULT_MAX_CLIP_GAP_SECONDS
                )
            ),
        )


@dataclasses.dataclass(frozen=True)
class State:
    # Historical field names are retained for state-file compatibility.
    # last_attempt and attempts describe cluster starts and daily counts.
    # hour includes the UTC offset to distinguish repeated DST hours.
    enabled: bool = False
    last_attempt: float | None = None
    day: str | None = None
    hour: str | None = None
    attempts: int = 0


@dataclasses.dataclass(frozen=True)
class Cluster:
    clips: tuple[Path, ...]
    gaps: tuple[float, ...]


@dataclasses.dataclass(frozen=True)
class Decision:
    play: bool
    reason: str
    cluster: Cluster | None = None


def parse_time(value: str) -> dt.time:
    if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError(f"invalid HH:MM time: {value!r}")
    hour, minute = value.split(":")
    return dt.time(int(hour), int(minute))


def is_night(now: dt.datetime, settings: Settings) -> bool:
    current = now.time().replace(tzinfo=None)
    start = settings.night_start
    end = settings.night_end
    if start > end:
        return current >= start or current < end
    return start <= current < end


def category_at(now: dt.datetime, settings: Settings) -> str:
    return "night" if is_night(now, settings) else "day"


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


def default_clips_root() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return data_home.expanduser() / "presence-sound" / "clips"


def default_clips_dir() -> Path:
    configured = os.environ.get("PRESENCE_SOUND_DAY_CLIPS") or os.environ.get(
        "PRESENCE_SOUND_CLIPS"
    )
    if configured:
        return Path(configured).expanduser()

    root = default_clips_root()
    day = root / "day"
    if list_clips(day):
        return day
    if list_clips(root):
        # Compatibility with clips created before categories were introduced.
        return root

    bundled = os.environ.get("PRESENCE_SOUND_TEST_CLIPS")
    return Path(bundled).expanduser() if bundled else root


def default_night_clips_dir() -> Path:
    configured = os.environ.get("PRESENCE_SOUND_NIGHT_CLIPS")
    if configured:
        return Path(configured).expanduser()
    return default_clips_root() / "night"


def default_alarm_clips_dir() -> Path:
    configured = os.environ.get("PRESENCE_SOUND_ALARM_CLIPS")
    if configured:
        return Path(configured).expanduser()
    return default_clips_root() / "alarm"


def load_state(state_dir: Path) -> State:
    path = state_dir / "state.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("state is not an object")

        enabled = raw.get("enabled", False)
        last_attempt = raw.get("last_attempt")
        day = raw.get("day")
        hour = raw.get("hour")
        attempts = raw.get("attempts", 0)
        if type(enabled) is not bool:
            raise ValueError("enabled is not a boolean")
        if last_attempt is not None and (
            isinstance(last_attempt, bool) or not isinstance(last_attempt, (int, float))
        ):
            raise ValueError("last_attempt is not a timestamp")
        if day is not None and not isinstance(day, str):
            raise ValueError("day is not a string")
        if hour is not None:
            if not isinstance(hour, str):
                raise ValueError("hour is not a string")
            if not re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}[+-][0-9]{4}", hour
            ):
                raise ValueError("hour has an invalid format")
        if type(attempts) is not int or attempts < 0:
            raise ValueError("attempts is not a non-negative integer")

        return State(
            enabled=enabled,
            last_attempt=last_attempt,
            day=day,
            hour=hour,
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


def hour_key(now: dt.datetime) -> str:
    """Identify a local hour, including its offset for repeated DST hours."""
    return now.strftime("%Y-%m-%dT%H%z")


def scheduled_minute(now: dt.datetime) -> int:
    """Return a stable, randomized-looking minute for this local date and hour."""
    key = f"{hour_key(now)}:presence-sound"
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % HOUR_MINUTE_SLOTS


def decide(
    state: State,
    clips: Sequence[Path],
    now: dt.datetime,
    settings: Settings,
    rng: random.Random,
    category: str = "day",
) -> Decision:
    if not state.enabled:
        return Decision(False, "away mode is off")

    current_hour = hour_key(now)
    if state.hour == current_hour:
        return Decision(False, "hour already has a cluster")
    if state.hour is None and state.last_attempt is not None:
        # Compatibility with state written before hourly keys were introduced.
        last = dt.datetime.fromtimestamp(state.last_attempt, tz=now.tzinfo)
        if hour_key(last) == current_hour:
            return Decision(False, "hour already has a cluster")

    if not clips:
        return Decision(False, f"no {category} WAV clips found")

    target_minute = scheduled_minute(now)
    if now.minute < target_minute:
        return Decision(False, f"waiting for hourly minute {target_minute}")

    size = rng.randint(settings.min_cluster_size, settings.max_cluster_size)
    selected = tuple(rng.choice(clips) for _ in range(size))
    gaps = tuple(
        rng.uniform(settings.min_clip_gap_seconds, settings.max_clip_gap_seconds)
        for _ in range(size - 1)
    )
    return Decision(True, "play", Cluster(selected, gaps))


def record_cluster(state: State, now: dt.datetime) -> State:
    today = now.date().isoformat()
    clusters = state.attempts + 1 if state.day == today else 1
    return dataclasses.replace(
        state,
        last_attempt=now.timestamp(),
        day=today,
        hour=hour_key(now),
        attempts=clusters,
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
    clock: Callable[[], dt.datetime] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    night_clips_dir: Path | None = None,
) -> str:
    if now is None:
        clock = clock or (lambda: dt.datetime.now().astimezone())
        now = clock()
    else:
        clock = clock or (lambda: now)
    rng = rng or random.Random()
    category = category_at(now, settings)
    active_clips_dir = clips_dir
    volume = settings.day_volume
    if category == "night":
        active_clips_dir = night_clips_dir or default_night_clips_dir()
        volume = settings.night_volume

    with state_lock(state_dir):
        state = load_state(state_dir)
        clips = list_clips(active_clips_dir) if state.enabled else []
        decision = decide(state, clips, now, settings, rng, category)
        if decision.play:
            # Count clusters before playback so failures cannot cause rapid retries.
            save_state(state_dir, record_cluster(state, now))

    if not decision.play:
        logging.debug("Presence sound skipped: %s", decision.reason)
        return decision.reason

    assert decision.cluster is not None
    cluster = decision.cluster
    for index, clip in enumerate(cluster.clips):
        # Recheck between clips so off and category boundaries stop playback.
        if not load_state(state_dir).enabled:
            logging.info("Stopping cluster: away mode is off")
            return "cluster stopped: away mode off"
        if category_at(clock(), settings) != category:
            logging.info("Stopping cluster: day/night boundary")
            return "cluster stopped: day/night boundary"

        try:
            player(clip, volume)
        except (OSError, subprocess.SubprocessError) as error:
            logging.error("Presence sound playback failed for %s: %s", clip, error)
            return "playback failed"

        if index + 1 < len(cluster.clips):
            sleep(cluster.gaps[index])

    logging.info("Presence sound cluster finished: %d clips", len(cluster.clips))
    return "played"


def run_alarm(
    state_dir: Path,
    clips_dir: Path,
    settings: Settings,
    rng: random.Random | None = None,
    player: Callable[[Path, float], None] | None = None,
) -> str:
    """Play one morning alarm clip; the daily timer supplies scheduling."""
    if player is None:
        player = play_clip
    with state_lock(state_dir):
        state = load_state(state_dir)
        clips = list_clips(clips_dir) if state.enabled else []

    if not state.enabled:
        logging.debug("Morning alarm skipped: away mode is off")
        return "away mode is off"
    if not clips:
        return "no alarm WAV clips found"

    clip = (rng or random.Random()).choice(clips)
    if not load_state(state_dir).enabled:
        logging.debug("Morning alarm skipped: away mode is off")
        return "away mode is off"

    try:
        player(clip, settings.day_volume)
    except (OSError, subprocess.SubprocessError) as error:
        logging.error("Morning alarm playback failed for %s: %s", clip, error)
        return "playback failed"

    logging.info("Morning alarm finished: %s", clip.name)
    return "played"


def run_camera(state_dir: Path) -> int:
    """Exec the localhost-only webcam stream when away mode is enabled."""
    if not load_state(state_dir).enabled:
        logging.info("Camera skipped: away mode is off")
        return 0

    device = os.environ.get("PRESENCE_CAMERA_DEVICE", DEFAULT_CAMERA_DEVICE)
    arguments = [
        "ustreamer",
        f"--device={device}",
        f"--host={CAMERA_HOST}",
        f"--port={CAMERA_PORT}",
    ]
    logging.info("Starting webcam stream on http://%s:%d", CAMERA_HOST, CAMERA_PORT)
    os.execvp(arguments[0], arguments)
    return 0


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
        result = run_systemctl(
            "start",
            "presence-sound.timer",
            "presence-sound-alarm.timer",
            "presence-camera.service",
        )
    else:
        result = run_systemctl(
            "stop",
            "presence-camera.service",
            "presence-sound.service",
            "presence-sound.timer",
            "presence-sound-alarm.service",
            "presence-sound-alarm.timer",
        )

    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        message = f"Away mode {'on' if enabled else 'off'} was saved, but systemctl failed"
        print(f"{message}: {detail}" if detail else message, file=sys.stderr)
        return 1

    if enabled:
        print("Away mode on; presence sounds and the localhost camera are enabled.")
    else:
        print(
            "Away mode off; sounds and camera are disabled and the setting survives reboots."
        )
    return 0


def test_playback(
    clips_dir: Path,
    settings: Settings,
    clip: Path | None = None,
    category: str = "day",
) -> None:
    if clip is None:
        clips = list_clips(clips_dir)
        if not clips:
            raise ValueError(f"no {category} WAV clips found in {clips_dir}")
        clip = random.Random().choice(clips)
    if clip.suffix.lower() != ".wav" or not clip.is_file():
        raise ValueError(f"test clip is not a readable WAV file: {clip}")

    # Explicit manual test: bypass the schedule, but never the volume cap.
    volume = settings.night_volume if category == "night" else settings.day_volume
    play_clip(clip, volume)
    print(f"Played {category} test clip: {clip}")


def print_status(
    state_dir: Path,
    clips_dir: Path,
    night_clips_dir: Path,
    alarm_clips_dir: Path,
    settings: Settings,
) -> None:
    state = load_state(state_dir)
    day_clips = list_clips(clips_dir)
    night_clips = list_clips(night_clips_dir)
    alarm_clips = list_clips(alarm_clips_dir)
    now = dt.datetime.now().astimezone()
    attempts = state.attempts if state.day == now.date().isoformat() else 0

    unit_states = {}
    for unit in (
        "presence-sound.timer",
        "presence-sound-alarm.timer",
        "presence-camera.service",
    ):
        try:
            result = run_systemctl("is-active", unit)
            unit_states[unit] = result.stdout.strip() or "unknown"
        except (OSError, subprocess.SubprocessError) as error:
            unit_states[unit] = f"unknown ({error})"

    if state.last_attempt is None:
        last_attempt = "never"
    else:
        last_attempt = (
            dt.datetime.fromtimestamp(state.last_attempt, tz=dt.timezone.utc)
            .astimezone()
            .isoformat(timespec="seconds")
        )

    print(f"Away mode: {'on' if state.enabled else 'off'}")
    print(f"Cluster timer: {unit_states['presence-sound.timer']}")
    print(f"Alarm timer: {unit_states['presence-sound-alarm.timer']}")
    print(f"Camera service: {unit_states['presence-camera.service']}")
    print("Camera stream: localhost:8080 via Tailscale Serve")
    print(f"Day clips: {clips_dir} ({len(day_clips)} WAV files)")
    print(f"Night clips: {night_clips_dir} ({len(night_clips)} WAV files)")
    print(f"Alarm clips: {alarm_clips_dir} ({len(alarm_clips)} WAV files)")
    print(f"Clusters today: {attempts}")
    print("Schedule: one cluster per hour using day/night categories")
    print("Morning alarm: 08:00 local time at day volume")
    print(f"Last cluster: {last_attempt}")
    print(
        f"Cluster size: {settings.min_cluster_size}-{settings.max_cluster_size} clips, "
        f"{settings.min_clip_gap_seconds:g}-{settings.max_clip_gap_seconds:g}s between clips"
    )
    print(
        f"Night hours: {settings.night_start.strftime('%H:%M')}-"
        f"{settings.night_end.strftime('%H:%M')} local time"
    )
    print(f"Day volume: {settings.day_volume:.3f}")
    print(f"Night volume: {settings.night_volume:.3f}")
    print(f"Volume cap: {VOLUME_LIMIT:.3f}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="presence-sound",
        description="Local presence sounds and a localhost webcam, off by default.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="run one scheduler check (used by the user timer)")
    commands.add_parser("alarm", help="play one morning alarm clip (used by the daily timer)")
    commands.add_parser("camera", help="start the localhost webcam stream if away mode is on")
    commands.add_parser("on", help="enable away mode and start presence outputs")
    commands.add_parser("off", help="disable away mode and stop presence outputs immediately")
    commands.add_parser("status", help="show away mode, units, camera, clips, and limits")
    test = commands.add_parser("test", help="play one explicit test clip, bypassing the schedule")
    test.add_argument("--clip", type=Path, help="play this WAV file instead of a random clip")
    test.add_argument(
        "--category",
        choices=("day", "night", "alarm"),
        help="clip category and volume to use (default: current day/night period)",
    )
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

    if args.command == "camera":
        try:
            return run_camera(state_dir)
        except OSError as error:
            logging.error("Could not start camera: %s", error)
            return 1

    try:
        settings = Settings.from_env()
        day_clips_dir = default_clips_dir()
        night_clips_dir = default_night_clips_dir()
        alarm_clips_dir = default_alarm_clips_dir()
        if args.command == "run":
            result = run_once(
                state_dir,
                day_clips_dir,
                settings,
                night_clips_dir=night_clips_dir,
            )
            missing_clips = result.startswith("no ") and result.endswith("WAV clips found")
            return 1 if result == "playback failed" or missing_clips else 0
        if args.command == "alarm":
            result = run_alarm(state_dir, alarm_clips_dir, settings)
            missing_clips = result.startswith("no ") and result.endswith("WAV clips found")
            return 1 if result == "playback failed" or missing_clips else 0
        if args.command == "test":
            clip = args.clip.expanduser() if args.clip else None
            category = args.category or category_at(dt.datetime.now().astimezone(), settings)
            clips_dirs = {
                "day": day_clips_dir,
                "night": night_clips_dir,
                "alarm": alarm_clips_dir,
            }
            test_playback(clips_dirs[category], settings, clip, category)
            return 0
        if args.command == "status":
            print_status(
                state_dir, day_clips_dir, night_clips_dir, alarm_clips_dir, settings
            )
            return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        logging.error("%s", error)
        return 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
