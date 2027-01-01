from __future__ import annotations

from array import array
import dataclasses
import datetime as dt
import json
import os
from pathlib import Path
import random
import stat
import sys
import tempfile
import unittest
import wave
from unittest import mock

import generate_test_clips as generator
import presence_sound as presence


UTC = dt.timezone.utc


def at(hour: int, minute: int = 0, day: int = 15) -> dt.datetime:
    return dt.datetime(2026, 1, day, hour, minute, tzinfo=UTC)


class FakeRandom(random.Random):
    def __init__(self, value: float = 0.0) -> None:
        super().__init__(0)
        self.value = value

    def random(self) -> float:
        return self.value

    def choice(self, sequence):
        return sequence[0]


class QuietHoursTests(unittest.TestCase):
    def test_overnight_quiet_hours_and_boundaries(self) -> None:
        settings = presence.Settings()
        self.assertTrue(presence.is_quiet(at(22), settings))
        self.assertTrue(presence.is_quiet(at(23), settings))
        self.assertTrue(presence.is_quiet(at(2), settings))
        self.assertTrue(presence.is_quiet(at(7, 59), settings))
        self.assertFalse(presence.is_quiet(at(8), settings))
        self.assertFalse(presence.is_quiet(at(12), settings))
        self.assertFalse(presence.is_quiet(at(21, 59), settings))

    def test_daytime_quiet_hours(self) -> None:
        settings = presence.Settings(
            quiet_start=dt.time(12, 0),
            quiet_end=dt.time(14, 0),
        )
        self.assertFalse(presence.is_quiet(at(11, 59), settings))
        self.assertTrue(presence.is_quiet(at(12), settings))
        self.assertTrue(presence.is_quiet(at(13), settings))
        self.assertFalse(presence.is_quiet(at(14), settings))

    def test_equal_endpoints_fail_closed(self) -> None:
        settings = presence.Settings(
            quiet_start=dt.time(12, 0),
            quiet_end=dt.time(12, 0),
        )
        for hour in (0, 8, 12, 18, 23):
            self.assertTrue(presence.is_quiet(at(hour), settings))

    def test_time_parser_rejects_invalid_values(self) -> None:
        for value in ("24:00", "12:60", "8:00", "noon", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                presence.parse_time(value)


class DecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = at(12)
        self.settings = presence.Settings()
        self.clips = [Path("keyboard.wav"), Path("drawer.wav")]

    def enabled_state(self) -> presence.State:
        return presence.State(enabled=True, day=self.now.date().isoformat())

    def test_disabled_state_never_plays(self) -> None:
        decision = presence.decide(
            presence.State(), self.clips, self.now, self.settings, FakeRandom(0)
        )
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "away mode is off")

    def test_quiet_hours_never_play(self) -> None:
        decision = presence.decide(
            self.enabled_state(), self.clips, at(23), self.settings, FakeRandom(0)
        )
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "quiet hours")

    def test_daily_limit(self) -> None:
        state = presence.State(
            enabled=True,
            day=self.now.date().isoformat(),
            attempts=self.settings.max_per_day,
        )
        decision = presence.decide(state, self.clips, self.now, self.settings, FakeRandom(0))
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "daily attempt limit reached")

    def test_minimum_gap(self) -> None:
        recent = presence.State(
            enabled=True,
            last_attempt=(self.now - dt.timedelta(minutes=30)).timestamp(),
            day=self.now.date().isoformat(),
        )
        decision = presence.decide(recent, self.clips, self.now, self.settings, FakeRandom(0))
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "minimum gap has not elapsed")

        older = dataclasses.replace(
            recent,
            last_attempt=(self.now - dt.timedelta(minutes=91)).timestamp(),
        )
        decision = presence.decide(older, self.clips, self.now, self.settings, FakeRandom(0))
        self.assertTrue(decision.play)
        self.assertEqual(decision.clip, self.clips[0])

    def test_random_skip_and_selection(self) -> None:
        skipped = presence.decide(
            self.enabled_state(), self.clips, self.now, self.settings, FakeRandom(0.5)
        )
        self.assertFalse(skipped.play)
        self.assertEqual(skipped.reason, "random skip")

        played = presence.decide(
            self.enabled_state(), self.clips, self.now, self.settings, FakeRandom(0)
        )
        self.assertTrue(played.play)
        self.assertEqual(played.clip, self.clips[0])

    def test_new_day_resets_daily_count_but_not_gap(self) -> None:
        state = presence.State(
            enabled=True,
            last_attempt=(self.now - dt.timedelta(hours=2)).timestamp(),
            day=(self.now - dt.timedelta(days=1)).date().isoformat(),
            attempts=self.settings.max_per_day,
        )
        decision = presence.decide(state, self.clips, self.now, self.settings, FakeRandom(0))
        self.assertTrue(decision.play)
        recorded = presence.record_attempt(state, self.now)
        self.assertEqual(recorded.attempts, 1)
        self.assertEqual(recorded.day, self.now.date().isoformat())

    def test_no_clips_does_not_play(self) -> None:
        decision = presence.decide(
            self.enabled_state(), [], self.now, self.settings, FakeRandom(0)
        )
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "no WAV clips found")

    def test_settings_enforce_volume_cap_and_nonnegative_limits(self) -> None:
        for kwargs in (
            {"volume": 1.01},
            {"volume": -0.01},
            {"probability": 1.01},
            {"min_gap_minutes": -1},
            {"max_per_day": -1},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                presence.Settings(**kwargs)
        self.assertEqual(presence.Settings(volume=1.0).volume, 1.0)


class StateTests(unittest.TestCase):
    def test_missing_state_is_off_and_round_trip_preserves_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            self.assertEqual(presence.load_state(state_dir), presence.State())

            expected = presence.State(
                enabled=True,
                last_attempt=123.5,
                day="2026-01-15",
                attempts=2,
            )
            presence.save_state(state_dir, expected)
            self.assertEqual(presence.load_state(state_dir), expected)
            self.assertEqual(
                stat.S_IMODE((state_dir / "state.json").stat().st_mode),
                0o600,
            )

            presence.set_enabled(state_dir, False)
            disabled = presence.load_state(state_dir)
            self.assertFalse(disabled.enabled)
            self.assertEqual(disabled.attempts, 2)
            self.assertEqual(disabled.last_attempt, 123.5)

    def test_corrupt_state_fails_off(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            state_dir.mkdir(exist_ok=True)
            (state_dir / "state.json").write_text(
                json.dumps({"enabled": True, "attempts": "invalid"}),
                encoding="utf-8",
            )
            with self.assertLogs(level="WARNING"):
                state = presence.load_state(state_dir)
            self.assertEqual(state, presence.State())

    def test_clip_listing_is_sorted_and_wav_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            clips_dir = Path(temporary)
            for name in ("z.wav", "a.WAV", "ignore.txt", "other.ogg"):
                (clips_dir / name).write_bytes(b"test")
            self.assertEqual(
                [path.name for path in presence.list_clips(clips_dir)],
                ["a.WAV", "z.wav"],
            )

    def test_explicit_clips_directory_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with mock.patch.dict(os.environ, {"PRESENCE_SOUND_CLIPS": temporary}):
                self.assertEqual(presence.default_clips_dir(), Path(temporary))

    def test_personal_clips_override_bundled_test_clips(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data_home = root / "data"
            personal = data_home / "presence-sound" / "clips"
            personal.mkdir(parents=True)
            personal_clip = personal / "personal.wav"
            personal_clip.write_bytes(b"test")
            bundled = root / "bundled"
            bundled.mkdir()
            (bundled / "test.wav").write_bytes(b"test")
            environment = {
                "XDG_DATA_HOME": str(data_home),
                "PRESENCE_SOUND_TEST_CLIPS": str(bundled),
            }

            with mock.patch.dict(os.environ, environment, clear=True):
                self.assertEqual(presence.default_clips_dir(), personal)
                personal_clip.unlink()
                self.assertEqual(presence.default_clips_dir(), bundled)


class AwayCommandTests(unittest.TestCase):
    @mock.patch.object(presence, "run_systemctl")
    def test_on_persists_flag_and_starts_timer(self, systemctl: mock.Mock) -> None:
        systemctl.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as temporary, mock.patch("builtins.print"):
            state_dir = Path(temporary)
            self.assertEqual(presence.change_away(state_dir, True), 0)
            self.assertTrue(presence.load_state(state_dir).enabled)
            systemctl.assert_called_once_with("start", "presence-sound.timer")

    @mock.patch.object(presence, "run_systemctl")
    def test_off_persists_flag_and_stops_service_and_timer(self, systemctl: mock.Mock) -> None:
        systemctl.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as temporary, mock.patch("builtins.print"):
            state_dir = Path(temporary)
            presence.save_state(state_dir, presence.State(enabled=True))
            self.assertEqual(presence.change_away(state_dir, False), 0)
            self.assertFalse(presence.load_state(state_dir).enabled)
            systemctl.assert_called_once_with(
                "stop", "presence-sound.service", "presence-sound.timer"
            )

    @mock.patch.object(presence, "run_systemctl")
    def test_off_remains_disabled_when_systemctl_fails(self, systemctl: mock.Mock) -> None:
        systemctl.return_value = mock.Mock(returncode=1, stdout="", stderr="failure")
        with tempfile.TemporaryDirectory() as temporary, mock.patch("builtins.print"):
            state_dir = Path(temporary)
            presence.save_state(state_dir, presence.State(enabled=True))
            self.assertEqual(presence.change_away(state_dir, False), 1)
            self.assertFalse(presence.load_state(state_dir).enabled)


class RunOnceTests(unittest.TestCase):
    def test_play_records_attempt_and_uses_capped_volume(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "clips"
            clips_dir.mkdir()
            clip = clips_dir / "keyboard.wav"
            clip.write_bytes(b"test")
            now = at(12)
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock()

            result = presence.run_once(
                state_dir,
                clips_dir,
                presence.Settings(),
                now=now,
                rng=FakeRandom(0),
                player=player,
            )

            self.assertEqual(result, "played")
            player.assert_called_once_with(clip, presence.DEFAULT_VOLUME)
            state = presence.load_state(state_dir)
            self.assertEqual(state.attempts, 1)
            self.assertEqual(state.last_attempt, now.timestamp())

    def test_quiet_hours_do_not_call_player_or_record_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "clips"
            clips_dir.mkdir()
            (clips_dir / "keyboard.wav").write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock()

            result = presence.run_once(
                state_dir,
                clips_dir,
                presence.Settings(),
                now=at(23),
                rng=FakeRandom(0),
                player=player,
            )

            self.assertEqual(result, "quiet hours")
            player.assert_not_called()
            self.assertEqual(presence.load_state(state_dir).attempts, 0)

    def test_failed_playback_is_counted_to_prevent_rapid_retries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "clips"
            clips_dir.mkdir()
            (clips_dir / "keyboard.wav").write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock(side_effect=OSError("no audio"))

            with self.assertLogs(level="ERROR") as logs:
                result = presence.run_once(
                    state_dir,
                    clips_dir,
                    presence.Settings(),
                    now=at(12),
                    rng=FakeRandom(0),
                    player=player,
                )

            self.assertEqual(result, "playback failed")
            self.assertIn("no audio", "\n".join(logs.output))
            self.assertEqual(presence.load_state(state_dir).attempts, 1)


class PlayerTests(unittest.TestCase):
    @mock.patch.object(presence.subprocess, "run")
    def test_player_uses_absolute_path_and_bounded_volume(self, run: mock.Mock) -> None:
        run.return_value = mock.Mock(returncode=0)
        presence.play_clip(Path("keyboard.wav"), 0.25)

        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["pw-play", "--volume=0.250"])
        self.assertTrue(Path(command[2]).is_absolute())
        self.assertTrue(run.call_args.kwargs["check"])
        self.assertEqual(
            run.call_args.kwargs["timeout"], presence.PLAYER_TIMEOUT_SECONDS
        )

    @mock.patch.object(presence.subprocess, "run")
    def test_player_accepts_volume_at_cap(self, run: mock.Mock) -> None:
        run.return_value = mock.Mock(returncode=0)
        presence.play_clip(Path("keyboard.wav"), presence.VOLUME_LIMIT)
        self.assertEqual(run.call_args.args[0][1], "--volume=1.000")

    @mock.patch.object(presence.subprocess, "run")
    def test_player_rejects_volume_above_cap(self, run: mock.Mock) -> None:
        with self.assertRaises(ValueError):
            presence.play_clip(Path("keyboard.wav"), 1.01)
        run.assert_not_called()


class GeneratedClipTests(unittest.TestCase):
    def test_generated_clips_are_short_mono_wavs_with_bounded_samples(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            paths = generator.generate(Path(temporary))
            self.assertEqual(len(paths), 3)
            for path in paths:
                with self.subTest(path=path.name), wave.open(str(path), "rb") as clip:
                    self.assertEqual(clip.getnchannels(), 1)
                    self.assertEqual(clip.getsampwidth(), 2)
                    self.assertEqual(clip.getframerate(), generator.RATE)
                    frames = clip.getnframes()
                    self.assertGreater(frames, 0)
                    self.assertLessEqual(frames / generator.RATE, 2.0)
                    samples = array("h", clip.readframes(frames))
                if sys.byteorder != "little":
                    samples.byteswap()
                self.assertLessEqual(max(abs(sample) for sample in samples), 7000)


if __name__ == "__main__":
    unittest.main()
