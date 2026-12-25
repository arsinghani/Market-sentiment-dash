import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "monitor"))
import check

NOW = datetime(2026, 12, 23, 16, 0, tzinfo=timezone.utc)  # Wednesday, market hours
QUOTES = {"q": dict.fromkeys("abcdef", {})}


def run(minutes_ago, conclusion="success", status="completed", now=NOW):
    return {"id": 1, "status": status, "conclusion": conclusion, "html_url": "u",
            "created_at": (now - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")}


def steady(start=2, now=NOW):
    return [run(m, now=now) for m in range(start, 200, 5)]


def live(minutes_ago=2, **extra):
    return {"updated": int((NOW - timedelta(minutes=minutes_ago)).timestamp()), **extra}


def found(problems):
    return {k for k, v in problems.items() if v not in (None, check.UNKNOWN)}


class Diagnose(unittest.TestCase):
    def check(self, runs, page=None, quotes=QUOTES, now=NOW):
        problems, reason = check.diagnose(now, runs, page or live(), quotes)
        return found(problems), reason

    def test_healthy(self):
        self.assertEqual(self.check(steady()), (set(), None))

    def test_due(self):
        self.assertEqual(self.check(steady(5)), (set(), "refresh is due"))

    def test_running_refresh_is_left_alone(self):
        self.assertEqual(self.check([run(1, None, "in_progress")] + steady(6)), (set(), None))

    def test_one_failure_is_retried_quietly(self):
        problems, reason = self.check([run(1, "failure")] + steady(6))
        self.assertEqual(problems, set())
        self.assertIn("retry", reason)

    def test_repeated_failure_is_an_incident_and_backs_off(self):
        failed = [run(m, "failure") for m in (6, 11, 16)] + steady(21)
        self.assertEqual(self.check(failed), ({"refresh_failing"}, None))
        failed = [run(m, "failure") for m in (16, 21, 26)] + steady(31)
        self.assertIn("after a pause", self.check(failed)[1])

    def test_silent_schedule(self):
        self.assertEqual(self.check([run(100), run(400)]), ({"refresh_gaps"}, "refresh is due"))

    def test_cancelled_runs_do_not_count(self):
        self.assertEqual(self.check([run(1, "cancelled")] + steady(2)), (set(), None))

    def test_week_boundaries(self):
        sat = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
        problems, reason = check.diagnose(sat, [run(900, now=sat)], live(-3420), QUOTES)
        self.assertEqual((problems["refresh_gaps"], reason), (check.UNKNOWN, None))
        sunday = datetime(2026, 12, 27, 22, 10, tzinfo=timezone.utc)
        problems, reason = check.diagnose(sunday, [run(2900, now=sunday)], live(-3420), QUOTES)
        self.assertEqual((problems["refresh_gaps"], reason), (None, "refresh is due"))
        for day, hour, want in ((25, 21, 5), (25, 22, None), (27, 21, None), (27, 22, 15), (28, 7, 15), (28, 8, 5)):
            self.assertEqual(check.target_minutes(datetime(2026, 12, day, hour, tzinfo=timezone.utc)), want)

    def test_site_down(self):
        problems, _ = check.diagnose(NOW, steady(), None, QUOTES)
        self.assertEqual(found(problems), {"site_down"})
        self.assertEqual(problems["feeds_down"], check.UNKNOWN)

    def test_page_behind(self):
        self.assertEqual(self.check(steady(4), live(60)), ({"page_behind"}, "publish the page again"))
        self.assertEqual(self.check(steady(), live(12))[0], set())  # cached copy

    def test_feeds(self):
        t = NOW.timestamp()
        self.assertEqual(self.check(steady(), live(failing={"econ": t - 600}))[0], set())
        self.assertEqual(self.check(steady(), live(failing={"econ": t - 4000}))[0], {"feeds_down"})

    def test_quotes(self):
        self.assertEqual(self.check(steady(), quotes=None)[0], {"quotes_down"})


class Incidents(unittest.TestCase):
    def sync(self, problems, issues):
        calls = []

        def api(method, path, body=None):
            if method == "GET":
                return issues
            calls.append((method, path, body))
            return {"number": 9}

        with mock.patch.object(check, "api", api):
            check.sync_incidents(NOW, problems, "none")
        return calls

    def issue(self, login=check.BOT):
        return {"number": 7, "title": "[dashboard] " + check.TITLES["site_down"], "user": {"login": login}, "created_at": "x"}

    def test_opens_once_then_updates(self):
        self.assertEqual([c[:2] for c in self.sync({"site_down": {"url": "u"}}, [])], [("POST", "issues")])
        self.assertEqual([c[:2] for c in self.sync({"site_down": {"url": "u"}}, [self.issue()])], [("PATCH", "issues/7")])

    def test_closes_on_recovery_only(self):
        self.assertEqual(self.sync({"site_down": None}, [self.issue()])[-1][2]["state"], "closed")
        self.assertEqual(self.sync({"site_down": check.UNKNOWN}, [self.issue()]), [])

    def test_ignores_issues_from_others(self):
        self.assertEqual(self.sync({"site_down": None}, [self.issue("stranger")]), [])


if __name__ == "__main__":
    unittest.main()
