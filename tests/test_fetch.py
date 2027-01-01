import os
import sys
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fetch


AT = int(datetime(2026, 12, 30, 16, 59, tzinfo=fetch.ET).timestamp())


def reply(high, low, **meta):
    stamps = [int(datetime(2026, 12, d, tzinfo=fetch.ET).timestamp()) for d in (29, 30)]
    r = mock.Mock()
    r.json.return_value = {"chart": {"result": [{
        "timestamp": stamps, "meta": {"regularMarketPrice": 7406, "regularMarketTime": AT, **meta},
        "indicators": {"quote": [{"high": [7480, high], "low": [7440, low], "close": [7455, 7406]}]}}]}}
    return r


class DailyBackup(unittest.TestCase):
    def daily(self, r, day=30):
        with mock.patch.object(fetch.requests, "get", return_value=r):
            return fetch.daily("ES=F", date(2026, 12, day))

    def test_uses_previous_close_and_todays_range(self):
        self.assertEqual(self.daily(reply(7470, 7400)), dict(last=7406, asof=AT, close=7455, hi=7470, lo=7400))

    def test_leaves_out_a_zero_range(self):
        self.assertNotIn("hi", self.daily(reply(0, 0)))

    def test_holiday_shows_the_last_price_unchanged(self):
        self.assertEqual(self.daily(reply(7470, 7400), day=31), dict(last=7406, asof=AT, close=7406))

    def test_refuses_a_price_older_than_a_long_weekend(self):
        with self.assertRaises(RuntimeError):
            self.daily(reply(7470, 7400, regularMarketTime=AT - 5 * 86400), day=31)

    def test_refuses_evening_trades_mixed_into_the_finished_day(self):
        evening = int(datetime(2026, 12, 30, 19, 0, tzinfo=fetch.ET).timestamp())
        with self.assertRaises(RuntimeError):
            self.daily(reply(7470, 7400, regularMarketTime=evening), day=31)


class FollowProxy(unittest.TestCase):
    def follow(self, times, closes):
        index = fetch.pd.DatetimeIndex([datetime(2026, 12, 31, h, m, tzinfo=fetch.ET) for h, m in times])
        d = dict(last=7000.0, asof=int(datetime(2026, 12, 31, 8, 4, 59, tzinfo=fetch.ET).timestamp()))
        with mock.patch.object(fetch, "bars", return_value=fetch.pd.DataFrame({"Close": closes}, index=index)):
            return d, fetch.follow_proxy(d, "ES=F")

    def test_applies_the_funds_move_since_the_price(self):
        _, out = self.follow([(8, 0), (8, 30)], [700.0, 707.0])
        self.assertAlmostEqual(out["last"], 7070)
        self.assertEqual((out["est"], out["asof"]), ("SPY", int(datetime(2026, 12, 31, 8, 30, tzinfo=fetch.ET).timestamp())))

    def test_keeps_the_price_when_the_fund_cannot_help(self):
        for times in ([(4, 0), (8, 30)], [(7, 55), (8, 0)], [(8, 30), (8, 35)]):
            d, out = self.follow(times, [700.0, 707.0])
            self.assertEqual(out, d)


if __name__ == "__main__":
    unittest.main()
