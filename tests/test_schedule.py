"""The clock gate: America/Los_Angeles slots, both DST seasons, late crons, retries."""
from datetime import datetime, timezone

import is_right_time as gate


def at(ts):
    return datetime.fromisoformat(ts).replace(tzinfo=timezone.utc)


def due(ts, monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "DATA", tmp_path)
    return gate.due(at(ts))


def test_winter_morning_only_fires_at_six_pacific(monkeypatch, tmp_path):
    assert due("2026-12-07T13:00:00", monkeypatch, tmp_path) is None            # 05:00 PST
    assert due("2026-12-07T14:00:00", monkeypatch, tmp_path) == ("2026-12-07-am", "am")


def test_summer_morning_fires_an_hour_earlier_in_utc(monkeypatch, tmp_path):
    assert due("2026-07-07T13:00:00", monkeypatch, tmp_path) == ("2026-07-07-am", "am")


def test_evening_edition_belongs_to_the_pacific_date(monkeypatch, tmp_path):
    assert due("2026-12-08T01:00:00", monkeypatch, tmp_path) == ("2026-12-07-pm", "pm")
    assert due("2026-07-08T00:00:00", monkeypatch, tmp_path) == ("2026-07-07-pm", "pm")


def test_weekly_only_on_sunday_and_wins_over_the_morning_brief(monkeypatch, tmp_path):
    assert due("2026-12-06T16:00:00", monkeypatch, tmp_path) == ("2026-12-06-weekly", "weekly")   # Sunday 08:00 PST
    assert due("2026-07-05T15:00:00", monkeypatch, tmp_path) == ("2026-07-05-weekly", "weekly")   # Sunday 08:00 PDT
    assert due("2026-12-07T16:00:00", monkeypatch, tmp_path) == ("2026-12-07-am", "am")           # Monday: am retry window


def test_a_late_cron_still_runs_and_a_finished_edition_is_not_repeated(monkeypatch, tmp_path):
    assert due("2026-12-07T15:40:00", monkeypatch, tmp_path) == ("2026-12-07-am", "am")   # cron started 100 min late
    d = tmp_path / "editions" / "2026-12-07-am"
    d.mkdir(parents=True)
    (d / "edition.json").write_text('{"status": "published"}')
    assert due("2026-12-07T15:40:00", monkeypatch, tmp_path) is None


def test_a_held_edition_recorded_by_the_heartbeat_counts_as_done(monkeypatch, tmp_path):
    (tmp_path / "health.json").write_text('{"history": [{"edition": "2026-12-07-am", "outcome": "held"}]}')
    assert due("2026-12-07T14:05:00", monkeypatch, tmp_path) is None


def test_nothing_is_due_in_the_middle_of_the_day(monkeypatch, tmp_path):
    assert due("2026-12-07T12:30:00", monkeypatch, tmp_path) is None            # 04:30 PST, eleven and a half hours after the evening slot
    assert due("2026-12-08T00:30:00", monkeypatch, tmp_path) is None            # 16:30 PST, ten and a half hours after the morning slot


def test_a_run_started_hours_late_still_builds_the_edition(monkeypatch, tmp_path):
    assert due("2026-12-07T23:00:00", monkeypatch, tmp_path) == ("2026-12-07-am", "am")   # nine hours late


def test_healthcheck_flags_a_late_edition_and_a_failing_collector(monkeypatch, tmp_path):
    import healthcheck

    monkeypatch.setattr(gate, "DATA", tmp_path)
    monkeypatch.setattr(healthcheck, "DATA", tmp_path)
    (tmp_path / "health.json").write_text(
        '{"first_run_at": "2026-12-01T00:00:00Z", "last_run": {"edition": "2026-12-06-pm", "outcome": "published"},'
        ' "collectors": {"reddit": {"consecutive_failures": 3, "note": "HTTP 403"}, "hn": {"consecutive_failures": 0}}}')
    problems, _ = healthcheck.find_problems(at("2026-12-07T17:30:00"))       # 09:30 PST, am was due at 06:00
    assert set(problems) == {"Edition late: 2026-12-07-am", "Collector failing: reddit"}
    problems, _ = healthcheck.find_problems(at("2026-12-07T16:30:00"))       # only 2.5 hours late: not yet
    assert "Edition late: 2026-12-07-am" not in problems
    (tmp_path / "PAUSE").write_text("")
    problems, note = healthcheck.find_problems(at("2026-12-07T17:30:00"))
    assert "Edition late: 2026-12-07-am" not in problems and "paused" in note


def test_min_late_waits_for_the_regular_run(monkeypatch, tmp_path):
    monkeypatch.setattr(gate, "DATA", tmp_path)
    assert gate.due(at("2026-12-07T14:10:00"), min_late=25) is None                      # 10 minutes after the slot
    assert gate.due(at("2026-12-07T14:37:00"), min_late=25) == ("2026-12-07-am", "am")   # 37 minutes after


def test_an_empty_edition_is_retried_once_then_left_alone(monkeypatch, tmp_path):
    d = tmp_path / "editions" / "2026-12-07-am"
    d.mkdir(parents=True)
    (d / "edition.json").write_text('{"status": "empty"}')
    (tmp_path / "health.json").write_text('{"history": [{"edition": "2026-12-07-am", "outcome": "empty", "attempts": 1}]}')
    assert due("2026-12-07T14:20:00", monkeypatch, tmp_path) == ("2026-12-07-am", "am")
    (tmp_path / "health.json").write_text('{"history": [{"edition": "2026-12-07-am", "outcome": "empty", "attempts": 2}]}')
    assert due("2026-12-07T14:40:00", monkeypatch, tmp_path) is None
