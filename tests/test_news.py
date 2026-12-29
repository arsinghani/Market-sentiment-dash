import io
import os
import sys
import unittest
import urllib.error
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import news

NOW = news.stamp("20261229080000")


def row(title, site="cnbc.com", url="https://x.com/a", seen="20261229080000", published=""):
    f = [""] * 27
    f[1], f[3], f[4] = seen, site, url
    f[26] = f"<PAGE_TITLE>{title}</PAGE_TITLE>" + (f"<PAGE_PRECISEPUBTIMESTAMP>{published}</PAGE_PRECISEPUBTIMESTAMP>" if published else "")
    return "\t".join(f)


def item(title, minutes_ago, url):
    return {"ts": NOW - minutes_ago * 60, "n": title, "u": url, "s": "S"}


class News(unittest.TestCase):
    def test_keeps_market_news_only(self):
        self.assertEqual(len(news.parse(row("Oil prices jump after tanker attacks in Hormuz"))), 1)
        for bad in (row("Oil prices jump after tanker attacks in Hormuz", site="unknown.example"),
                    row("Oil prices jump after tanker attacks in Hormuz", url="javascript:alert(1)"),
                    row("Local school wins the regional chess tournament"),
                    row("Is Nvidia stock a buy before earnings this week?"),
                    row("Oil prices jump after tanker attacks in Hormuz", published="20261201000000")):
            self.assertEqual(news.parse(bad), [])

    def test_cleans_title_and_uses_publish_time(self):
        i = news.parse(row("Fed&#x27;s minutes show split on rate cuts | CNBC", published="20261229074100"))[0]
        self.assertEqual((i["n"], i["ts"]), ("Fed's minutes show split on rate cuts", news.stamp("20261229074100")))

    def test_newest_first_without_repeats_or_old_items(self):
        got = news.combine([item("Oil prices jump after tanker attacks", 50, "1"), item("Fed minutes show split on rate cuts", 5, "2"),
                            item("Oil prices jump after new tanker attacks", 20, "3"), item("Yen slides past key level", 1500, "4")], NOW)
        self.assertEqual([i["u"] for i in got], ["2", "1"])

    def update(self, before, missing=()):
        asked = []

        def get(name):
            if name == "lastupdate.txt":
                return b"1 a http://data.gdeltproject.org/gdeltv2/20261229080000.gkg.csv.zip"
            asked.append(name[:14])
            if name[:14] in missing:
                raise urllib.error.HTTPError(name, 404, "", {}, None)
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as z:
                z.writestr("f.csv", row("Oil prices jump after tanker attacks in Hormuz", seen=name[:14]))
            return b.getvalue()

        with mock.patch.object(news, "get", get):
            return news.update(before, NOW), asked

    def test_reads_only_new_files_and_skips_missing_ones(self):
        out, asked = self.update({"through": "20261229073000", "items": []}, missing=["20261229074500"])
        self.assertEqual(asked, ["20261229080000", "20261229074500"])
        self.assertEqual((out["through"], len(out["items"])), ("20261229080000", 1))
        self.assertEqual(len(self.update({})[1]), news.MAX_FILES)


if __name__ == "__main__":
    unittest.main()
