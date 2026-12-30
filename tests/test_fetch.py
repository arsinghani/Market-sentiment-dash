import os
import sys
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fetch


def reply(high, low, **meta):
    stamps = [int(datetime(2026, 12, d, tzinfo=fetch.ET).timestamp()) for d in (29, 30)]
    r = mock.Mock()
    r.json.return_value = {"chart": {"result": [{
        "timestamp": stamps, "meta": {"regularMarketPrice": 7406, "regularMarketTime": 5, **meta},
        "indicators": {"quote": [{"high": [7480, high], "low": [7440, low], "close": [7455, 7406]}]}}]}}
    return r


class DailyBackup(unittest.TestCase):
    def daily(self, r, day=30):
        with mock.patch.object(fetch.requests, "get", return_value=r):
            return fetch.daily("ES=F", date(2026, 12, day))

    def test_uses_previous_close_and_todays_range(self):
        self.assertEqual(self.daily(reply(7470, 7400)), dict(last=7406, asof=5, close=7455, hi=7470, lo=7400))

    def test_leaves_out_a_zero_range(self):
        self.assertNotIn("hi", self.daily(reply(0, 0)))

    def test_refuses_an_old_bar(self):
        with self.assertRaises(RuntimeError):
            self.daily(reply(7470, 7400), day=31)


if __name__ == "__main__":
    unittest.main()
