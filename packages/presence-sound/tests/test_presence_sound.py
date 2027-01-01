from __future__ import annotations

from array import array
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
    def __init__(
        self,
        value: float = 0.0,
        cluster_size: int | None = None,
        gap: float | None = None,
    ) -> None:
        super().__init__(0)
        self.value = value
        self.cluster_size = cluster_size
        self.gap = gap

    def random(self) -> float:
        return self.value

    def choice(self, sequence):
        return sequence[0]

    def randint(self, minimum: int, maximum: int) -> int:
        if self.cluster_size is None:
            return minimum
        assert minimum <= self.cluster_size <= maximum
        return self.cluster_size

    def uniform(self, minimum: float, maximum: float) -> float:
        if self.gap is None:
            return minimum
        assert minimum <= self.gap <= maximum
        return self.gap


class NightHoursTests(unittest.TestCase):
    def test_midnight_night_hours_and_boundaries(self) -> None:
        settings = presence.Settings()
        self.assertFalse(presence.is_night(at(12), settings))
        self.assertFalse(presence.is_night(at(23, 59), settings))
        self.assertTrue(presence.is_night(at(0), settings))
        self.assertTrue(presence.is_night(at(2), settings))
        self.assertTrue(presence.is_night(at(7, 59), settings))
        self.assertFalse(presence.is_night(at(8), settings))
        self.assertEqual(presence.category_at(at(0), settings), "night")
        self.assertEqual(presence.category_at(at(23, 59), settings), "day")
        self.assertEqual(presence.category_at(at(8), settings), "day")

    def test_daytime_night_hours(self) -> None:
        settings = presence.Settings(
            quiet_start=dt.time(12, 0),
            quiet_end=dt.time(14, 0),
        )
        self.assertFalse(presence.is_night(at(11, 59), settings))
        self.assertTrue(presence.is_night(at(12), settings))
        self.assertTrue(presence.is_night(at(13), settings))
        self.assertFalse(presence.is_night(at(14), settings))

    def test_equal_night_endpoints_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            presence.Settings(
                quiet_start=dt.time(12, 0),
                quiet_end=dt.time(12, 0),
            )

    def test_night_hours_environment_supports_new_and_legacy_names(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "PRESENCE_SOUND_NIGHT_START": "23:30",
                "PRESENCE_SOUND_NIGHT_END": "06:45",
            },
            clear=True,
        ):
            settings = presence.Settings.from_env()
            self.assertEqual(settings.night_start, dt.time(23, 30))
            self.assertEqual(settings.night_end, dt.time(6, 45))

        with mock.patch.dict(
            os.environ,
            {
                "PRESENCE_SOUND_QUIET_START": "21:30",
                "PRESENCE_SOUND_QUIET_END": "07:45",
            },
            clear=True,
        ):
            settings = presence.Settings.from_env()
            self.assertEqual(settings.night_start, dt.time(21, 30))
            self.assertEqual(settings.night_end, dt.time(7, 45))

    def test_time_parser_rejects_invalid_values(self) -> None:
        for value in ("24:00", "12:60", "8:00", "noon", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                presence.parse_time(value)


class DecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = at(12, 59)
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

    def test_missing_night_clips_reports_category(self) -> None:
        decision = presence.decide(
            self.enabled_state(),
            [],
            at(2),
            self.settings,
            FakeRandom(0),
            category="night",
        )
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "no night WAV clips found")

    def test_same_hour_is_deduplicated(self) -> None:
        now = at(12, 15)
        state = presence.State(
            enabled=True,
            last_attempt=at(12, 5).timestamp(),
            day=now.date().isoformat(),
            hour=presence.hour_key(now),
        )
        with mock.patch.object(presence, "scheduled_minute", return_value=0):
            decision = presence.decide(
                state, self.clips, now, self.settings, FakeRandom(0)
            )
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "hour already has a cluster")

    def test_legacy_same_hour_is_deduplicated(self) -> None:
        now = at(12, 15)
        state = presence.State(
            enabled=True,
            last_attempt=at(12, 5).timestamp(),
            day=now.date().isoformat(),
        )
        with mock.patch.object(presence, "scheduled_minute", return_value=0):
            decision = presence.decide(
                state, self.clips, now, self.settings, FakeRandom(0)
            )
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "hour already has a cluster")

    def test_no_minimum_gap_between_hours(self) -> None:
        now = at(12, 15)
        state = presence.State(
            enabled=True,
            last_attempt=at(11, 45).timestamp(),
            day=now.date().isoformat(),
            hour=presence.hour_key(at(11, 45)),
            attempts=1,
        )
        with mock.patch.object(presence, "scheduled_minute", return_value=0):
            decision = presence.decide(
                state, self.clips, now, self.settings, FakeRandom(0)
            )
        self.assertTrue(decision.play)

    def test_waits_for_hourly_minute_then_selects(self) -> None:
        with mock.patch.object(presence, "scheduled_minute", return_value=30):
            waiting = presence.decide(
                self.enabled_state(),
                self.clips,
                at(12, 15),
                self.settings,
                FakeRandom(0),
            )
            played = presence.decide(
                self.enabled_state(),
                self.clips,
                at(12, 30),
                self.settings,
                FakeRandom(0),
            )
        self.assertFalse(waiting.play)
        self.assertEqual(waiting.reason, "waiting for hourly minute 30")
        self.assertTrue(played.play)
        self.assertEqual(played.cluster.clips[0], self.clips[0])

    def test_cluster_size_gaps_and_schedule_defaults(self) -> None:
        self.assertEqual(presence.HOUR_MINUTE_SLOTS, 50)
        minute = presence.scheduled_minute(self.now)
        self.assertGreaterEqual(minute, 0)
        self.assertLess(minute, presence.HOUR_MINUTE_SLOTS)
        self.assertEqual(presence.scheduled_minute(self.now), minute)

        played = presence.decide(
            self.enabled_state(),
            self.clips,
            self.now,
            self.settings,
            FakeRandom(0, cluster_size=4, gap=45.0),
        )
        self.assertTrue(played.play)
        self.assertEqual(
            played.cluster,
            presence.Cluster(
                clips=(self.clips[0], self.clips[0], self.clips[0], self.clips[0]),
                gaps=(45.0, 45.0, 45.0),
            ),
        )

    def test_hour_key_distinguishes_repeated_dst_hours(self) -> None:
        first_offset = at(12).replace(tzinfo=dt.timezone(dt.timedelta(hours=1)))
        second_offset = at(12).replace(tzinfo=dt.timezone(dt.timedelta(hours=2)))
        self.assertNotEqual(
            presence.hour_key(first_offset),
            presence.hour_key(second_offset),
        )

    def test_every_hour_target_has_a_check_before_hour_end(self) -> None:
        timer_minutes = range(0, 60, 10)
        for target in range(presence.HOUR_MINUTE_SLOTS):
            with self.subTest(target=target):
                self.assertTrue(any(minute >= target for minute in timer_minutes))

    def test_new_day_resets_daily_count(self) -> None:
        previous_day = self.now - dt.timedelta(days=1)
        state = presence.State(
            enabled=True,
            last_attempt=previous_day.timestamp(),
            day=previous_day.date().isoformat(),
            attempts=20,
        )
        decision = presence.decide(
            state, self.clips, self.now, self.settings, FakeRandom(0)
        )
        self.assertTrue(decision.play)
        recorded = presence.record_cluster(state, self.now)
        self.assertEqual(recorded.attempts, 1)
        self.assertEqual(recorded.day, self.now.date().isoformat())
        self.assertEqual(recorded.hour, presence.hour_key(self.now))

    def test_no_clips_does_not_play(self) -> None:
        decision = presence.decide(
            self.enabled_state(), [], self.now, self.settings, FakeRandom(0)
        )
        self.assertFalse(decision.play)
        self.assertEqual(decision.reason, "no day WAV clips found")

    def test_settings_enforce_volume_cluster_and_gap_limits(self) -> None:
        for kwargs in (
            {"volume": 1.01},
            {"volume": -0.01},
            {"night_volume": 1.01},
            {"night_volume": -0.01},
            {"min_cluster_size": 0},
            {"min_cluster_size": 3, "max_cluster_size": 2},
            {"max_cluster_size": 5},
            {"min_clip_gap_seconds": -1.0},
            {"min_clip_gap_seconds": 30.0, "max_clip_gap_seconds": 20.0},
            {"max_clip_gap_seconds": 121.0},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                presence.Settings(**kwargs)
        self.assertEqual(presence.Settings(volume=1.0).volume, 1.0)
        self.assertEqual(presence.Settings(night_volume=1.0).night_volume, 1.0)
        self.assertEqual(presence.Settings().night_volume, 0.5)
        self.assertEqual(presence.Settings().day_volume, 1.0)
        self.assertEqual(presence.Settings().night_start, dt.time(0, 0))
        self.assertEqual(presence.Settings().night_end, dt.time(8, 0))
        self.assertEqual(presence.Settings().min_cluster_size, 2)
        self.assertEqual(presence.Settings().max_cluster_size, 4)

    def test_volume_environment_supports_categories_and_legacy_override(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"PRESENCE_SOUND_VOLUME": "0.8", "PRESENCE_SOUND_NIGHT_VOLUME": "0.2"},
            clear=True,
        ):
            settings = presence.Settings.from_env()
            self.assertEqual(settings.day_volume, 0.8)
            self.assertEqual(settings.night_volume, 0.2)

        with mock.patch.dict(
            os.environ,
            {"PRESENCE_SOUND_DAY_VOLUME": "0.7", "PRESENCE_SOUND_VOLUME": "0.8"},
            clear=True,
        ):
            self.assertEqual(presence.Settings.from_env().day_volume, 0.7)


class StateTests(unittest.TestCase):
    def test_missing_state_is_off_and_round_trip_preserves_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            self.assertEqual(presence.load_state(state_dir), presence.State())

            expected = presence.State(
                enabled=True,
                last_attempt=123.5,
                day="2026-01-15",
                hour="2026-01-15T12+0000",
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
            self.assertEqual(disabled.hour, "2026-01-15T12+0000")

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

    def test_invalid_hour_fails_off(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            (state_dir / "state.json").write_text(
                json.dumps({"enabled": True, "hour": "not-an-hour"}),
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

    def test_night_clips_directory_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with mock.patch.dict(os.environ, {"PRESENCE_SOUND_NIGHT_CLIPS": temporary}):
                self.assertEqual(presence.default_night_clips_dir(), Path(temporary))

    def test_alarm_clips_directory_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with mock.patch.dict(os.environ, {"PRESENCE_SOUND_ALARM_CLIPS": temporary}):
                self.assertEqual(presence.default_alarm_clips_dir(), Path(temporary))

    def test_day_subdirectory_priority_and_category_separation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_home = Path(temporary)
            root = data_home / "presence-sound" / "clips"
            day = root / "day"
            night = root / "night"
            alarm = root / "alarm"
            day.mkdir(parents=True)
            night.mkdir()
            alarm.mkdir()
            (root / "legacy.wav").write_bytes(b"test")
            (day / "day.wav").write_bytes(b"test")
            night_clip = night / "night.wav"
            alarm_clip = alarm / "alarm.wav"
            night_clip.write_bytes(b"test")
            alarm_clip.write_bytes(b"test")

            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(data_home)}, clear=True):
                self.assertEqual(presence.default_clips_dir(), day)
                self.assertEqual(presence.default_night_clips_dir(), night)
                self.assertEqual(presence.default_alarm_clips_dir(), alarm)
                night_clip.unlink()
                alarm_clip.unlink()
                self.assertEqual(presence.default_night_clips_dir(), night)
                self.assertEqual(presence.default_alarm_clips_dir(), alarm)
                self.assertEqual(presence.list_clips(night), [])
                self.assertEqual(presence.list_clips(alarm), [])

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
    def test_on_persists_flag_and_starts_outputs(self, systemctl: mock.Mock) -> None:
        systemctl.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as temporary, mock.patch("builtins.print"):
            state_dir = Path(temporary)
            self.assertEqual(presence.change_away(state_dir, True), 0)
            self.assertTrue(presence.load_state(state_dir).enabled)
            systemctl.assert_called_once_with(
                "start",
                "presence-sound.timer",
                "presence-sound-alarm.timer",
                "presence-camera.service",
            )

    @mock.patch.object(presence, "run_systemctl")
    def test_off_persists_flag_and_stops_services_and_timers(
        self, systemctl: mock.Mock
    ) -> None:
        systemctl.return_value = mock.Mock(returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as temporary, mock.patch("builtins.print"):
            state_dir = Path(temporary)
            presence.save_state(state_dir, presence.State(enabled=True))
            self.assertEqual(presence.change_away(state_dir, False), 0)
            self.assertFalse(presence.load_state(state_dir).enabled)
            systemctl.assert_called_once_with(
                "stop",
                "presence-camera.service",
                "presence-sound.service",
                "presence-sound.timer",
                "presence-sound-alarm.service",
                "presence-sound-alarm.timer",
            )

    @mock.patch.object(presence, "run_systemctl")
    def test_off_remains_disabled_when_systemctl_fails(self, systemctl: mock.Mock) -> None:
        systemctl.return_value = mock.Mock(returncode=1, stdout="", stderr="failure")
        with tempfile.TemporaryDirectory() as temporary, mock.patch("builtins.print"):
            state_dir = Path(temporary)
            presence.save_state(state_dir, presence.State(enabled=True))
            self.assertEqual(presence.change_away(state_dir, False), 1)
            self.assertFalse(presence.load_state(state_dir).enabled)


class CameraTests(unittest.TestCase):
    def test_camera_command_execs_loopback_stream_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            presence.save_state(state_dir, presence.State(enabled=True))
            with (
                mock.patch.object(presence, "default_state_dir", return_value=state_dir),
                mock.patch.object(presence.os, "execvp") as execvp,
                mock.patch.object(presence.logging, "basicConfig"),
                mock.patch.dict(
                    os.environ, {"PRESENCE_CAMERA_DEVICE": "/dev/video4"}, clear=True
                ),
            ):
                result = presence.main(["camera"])

            self.assertEqual(result, 0)
            execvp.assert_called_once_with(
                "ustreamer",
                [
                    "ustreamer",
                    "--device=/dev/video4",
                    "--host=127.0.0.1",
                    "--port=8080",
                ],
            )

    def test_camera_command_does_not_exec_when_off(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with (
                mock.patch.object(
                    presence, "default_state_dir", return_value=Path(temporary)
                ),
                mock.patch.object(presence.os, "execvp") as execvp,
                mock.patch.object(presence.logging, "basicConfig"),
            ):
                result = presence.main(["camera"])

            self.assertEqual(result, 0)
            execvp.assert_not_called()

    def test_camera_command_reports_exec_errors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            state_dir = Path(temporary)
            presence.save_state(state_dir, presence.State(enabled=True))
            with (
                mock.patch.object(presence, "default_state_dir", return_value=state_dir),
                mock.patch.object(
                    presence.os, "execvp", side_effect=OSError("missing ustreamer")
                ),
                mock.patch.object(presence.logging, "basicConfig"),
                self.assertLogs(level="ERROR") as logs,
            ):
                result = presence.main(["camera"])

            self.assertEqual(result, 1)
            self.assertIn("missing ustreamer", "\n".join(logs.output))


class ManualPlaybackTests(unittest.TestCase):
    def test_category_command_uses_matching_clips_and_volume(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            day_dir = root / "day"
            night_dir = root / "night"
            alarm_dir = root / "alarm"
            day_dir.mkdir()
            night_dir.mkdir()
            alarm_dir.mkdir()
            day_clip = day_dir / "keyboard.wav"
            night_clip = night_dir / "snoring.wav"
            alarm_clip = alarm_dir / "alarm.wav"
            day_clip.write_bytes(b"test")
            night_clip.write_bytes(b"test")
            alarm_clip.write_bytes(b"test")

            with (
                mock.patch.object(presence, "default_clips_dir", return_value=day_dir),
                mock.patch.object(
                    presence, "default_night_clips_dir", return_value=night_dir
                ),
                mock.patch.object(
                    presence, "default_alarm_clips_dir", return_value=alarm_dir
                ),
                mock.patch.object(presence, "play_clip") as player,
                mock.patch.object(presence.logging, "basicConfig"),
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch("builtins.print"),
            ):
                cases = (
                    ("day", day_clip, presence.DEFAULT_VOLUME),
                    ("night", night_clip, presence.DEFAULT_NIGHT_VOLUME),
                    ("alarm", alarm_clip, presence.DEFAULT_VOLUME),
                )
                for category, clip, volume in cases:
                    with self.subTest(category=category):
                        player.reset_mock()
                        self.assertEqual(
                            presence.main(["test", "--category", category]), 0
                        )
                        player.assert_called_once_with(clip, volume)


class AlarmTests(unittest.TestCase):
    def test_alarm_command_plays_one_clip_at_day_volume_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "alarm"
            clips_dir.mkdir()
            clip = clips_dir / "alarm.wav"
            clip.write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))

            with (
                mock.patch.object(presence, "default_state_dir", return_value=state_dir),
                mock.patch.object(presence, "default_clips_dir", return_value=root / "day"),
                mock.patch.object(
                    presence, "default_night_clips_dir", return_value=root / "night"
                ),
                mock.patch.object(
                    presence, "default_alarm_clips_dir", return_value=clips_dir
                ),
                mock.patch.object(presence, "play_clip") as player,
                mock.patch.object(presence.logging, "basicConfig"),
                mock.patch.dict(os.environ, {}, clear=True),
            ):
                result = presence.main(["alarm"])

            self.assertEqual(result, 0)
            player.assert_called_once_with(clip, presence.DEFAULT_VOLUME)

    def test_alarm_is_silent_when_off_or_clips_are_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "alarm"
            clips_dir.mkdir()
            clip = clips_dir / "alarm.wav"
            clip.write_bytes(b"test")
            player = mock.Mock()

            off = presence.run_alarm(
                state_dir, clips_dir, presence.Settings(), player=player
            )
            self.assertEqual(off, "away mode is off")

            presence.save_state(state_dir, presence.State(enabled=True))
            clip.unlink()
            missing = presence.run_alarm(
                state_dir, clips_dir, presence.Settings(), player=player
            )
            self.assertEqual(missing, "no alarm WAV clips found")
            player.assert_not_called()

    def test_alarm_playback_failure_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "alarm"
            clips_dir.mkdir()
            (clips_dir / "alarm.wav").write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock(side_effect=OSError("no audio"))

            with self.assertLogs(level="ERROR") as logs:
                result = presence.run_alarm(
                    state_dir, clips_dir, presence.Settings(), player=player
                )

            self.assertEqual(result, "playback failed")
            self.assertIn("no audio", "\n".join(logs.output))


class RunOnceTests(unittest.TestCase):
    def test_cluster_records_one_attempt_and_uses_capped_volume(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "clips"
            clips_dir.mkdir()
            clip = clips_dir / "keyboard.wav"
            clip.write_bytes(b"test")
            now = at(12, 59)
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock()
            sleep = mock.Mock()

            result = presence.run_once(
                state_dir,
                clips_dir,
                presence.Settings(),
                now=now,
                rng=FakeRandom(0, cluster_size=3, gap=30.0),
                player=player,
                sleep=sleep,
            )

            self.assertEqual(result, "played")
            player.assert_has_calls([mock.call(clip, presence.DEFAULT_VOLUME)] * 3)
            sleep.assert_has_calls([mock.call(30.0), mock.call(30.0)])
            state = presence.load_state(state_dir)
            self.assertEqual(state.attempts, 1)
            self.assertEqual(state.last_attempt, now.timestamp())

    def test_hourly_dedup_and_no_gap_between_hours(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "clips"
            clips_dir.mkdir()
            (clips_dir / "keyboard.wav").write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock()
            sleep = mock.Mock()

            with mock.patch.object(presence, "scheduled_minute", return_value=0):
                first = presence.run_once(
                    state_dir,
                    clips_dir,
                    presence.Settings(),
                    now=at(12, 55),
                    rng=FakeRandom(0, cluster_size=2, gap=30.0),
                    player=player,
                    sleep=sleep,
                )
                duplicate = presence.run_once(
                    state_dir,
                    clips_dir,
                    presence.Settings(),
                    now=at(12, 59),
                    rng=FakeRandom(0, cluster_size=2, gap=30.0),
                    player=player,
                    sleep=sleep,
                )
                next_hour = presence.run_once(
                    state_dir,
                    clips_dir,
                    presence.Settings(),
                    now=at(13, 0),
                    rng=FakeRandom(0, cluster_size=2, gap=30.0),
                    player=player,
                    sleep=sleep,
                )

            self.assertEqual(first, "played")
            self.assertEqual(duplicate, "hour already has a cluster")
            self.assertEqual(next_hour, "played")
            self.assertEqual(player.call_count, 4)
            self.assertEqual(sleep.call_count, 2)
            state = presence.load_state(state_dir)
            self.assertEqual(state.attempts, 2)
            self.assertEqual(state.last_attempt, at(13, 0).timestamp())

    def test_night_clips_play_at_night_volume(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            day_dir = root / "day"
            night_dir = root / "night"
            day_dir.mkdir()
            night_dir.mkdir()
            (day_dir / "keyboard.wav").write_bytes(b"test")
            (night_dir / "snoring.wav").write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock()

            with mock.patch.object(presence, "scheduled_minute", return_value=0):
                result = presence.run_once(
                    state_dir,
                    day_dir,
                    presence.Settings(min_cluster_size=1, max_cluster_size=1),
                    night_clips_dir=night_dir,
                    now=at(2),
                    rng=FakeRandom(0),
                    player=player,
                )

            self.assertEqual(result, "played")
            player.assert_called_once_with(
                night_dir / "snoring.wav", presence.DEFAULT_NIGHT_VOLUME
            )
            self.assertEqual(presence.load_state(state_dir).attempts, 1)

    def test_missing_night_clips_do_not_fall_back_to_day(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            day_dir = root / "day"
            night_dir = root / "night"
            day_dir.mkdir()
            night_dir.mkdir()
            (day_dir / "keyboard.wav").write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock()

            with mock.patch.object(presence, "scheduled_minute", return_value=0):
                result = presence.run_once(
                    state_dir,
                    day_dir,
                    presence.Settings(),
                    night_clips_dir=night_dir,
                    now=at(2),
                    rng=FakeRandom(0),
                    player=player,
                )

            self.assertEqual(result, "no night WAV clips found")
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
            sleep = mock.Mock()

            with self.assertLogs(level="ERROR") as logs:
                result = presence.run_once(
                    state_dir,
                    clips_dir,
                    presence.Settings(),
                    now=at(12, 59),
                    rng=FakeRandom(0),
                    player=player,
                    sleep=sleep,
                )

            self.assertEqual(result, "playback failed")
            self.assertIn("no audio", "\n".join(logs.output))
            self.assertEqual(presence.load_state(state_dir).attempts, 1)
            sleep.assert_not_called()

    def test_off_between_clips_stops_cluster(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            clips_dir = root / "clips"
            clips_dir.mkdir()
            (clips_dir / "keyboard.wav").write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))

            def disable_after_first_clip(clip: Path, volume: float) -> None:
                presence.set_enabled(state_dir, False)

            player = mock.Mock(side_effect=disable_after_first_clip)
            sleep = mock.Mock()
            result = presence.run_once(
                state_dir,
                clips_dir,
                presence.Settings(),
                now=at(12, 59),
                rng=FakeRandom(0, cluster_size=3, gap=30.0),
                player=player,
                sleep=sleep,
            )

            self.assertEqual(result, "cluster stopped: away mode off")
            self.assertEqual(player.call_count, 1)
            sleep.assert_called_once_with(30.0)
            state = presence.load_state(state_dir)
            self.assertFalse(state.enabled)
            self.assertEqual(state.attempts, 1)

    def assert_category_boundary(
        self, start: dt.datetime, boundary: dt.datetime, initial_category: str
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state_dir = root / "state"
            day_dir = root / "day"
            night_dir = root / "night"
            day_dir.mkdir()
            night_dir.mkdir()
            day_clip = day_dir / "keyboard.wav"
            night_clip = night_dir / "snoring.wav"
            day_clip.write_bytes(b"test")
            night_clip.write_bytes(b"test")
            presence.save_state(state_dir, presence.State(enabled=True))
            player = mock.Mock()
            sleep = mock.Mock()
            times = iter([start, boundary])

            with mock.patch.object(presence, "scheduled_minute", return_value=0):
                result = presence.run_once(
                    state_dir,
                    day_dir,
                    presence.Settings(),
                    night_clips_dir=night_dir,
                    now=start,
                    rng=FakeRandom(0, cluster_size=3, gap=30.0),
                    player=player,
                    clock=lambda: next(times),
                    sleep=sleep,
                )

            expected_clip = night_clip if initial_category == "night" else day_clip
            expected_volume = (
                presence.DEFAULT_NIGHT_VOLUME
                if initial_category == "night"
                else presence.DEFAULT_VOLUME
            )
            self.assertEqual(result, "cluster stopped: day/night boundary")
            player.assert_called_once_with(expected_clip, expected_volume)
            sleep.assert_called_once_with(30.0)

    def test_midnight_boundary_between_clips_stops_day_cluster(self) -> None:
        self.assert_category_boundary(at(23, 59), at(0, day=16), "day")

    def test_eight_am_boundary_between_clips_stops_night_cluster(self) -> None:
        self.assert_category_boundary(at(7, 59), at(8), "night")


class PlayerTests(unittest.TestCase):
    @mock.patch.object(presence.subprocess, "run")
    def test_player_uses_absolute_path_and_bounded_volume(self, run: mock.Mock) -> None:
        run.return_value = mock.Mock(returncode=0)
        presence.play_clip(Path("keyboard.wav"), presence.DEFAULT_NIGHT_VOLUME)

        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["pw-play", "--volume=0.500"])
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
