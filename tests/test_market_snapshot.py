import json
import io
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from live_server import LiveScreenerHandler
from market_snapshot import build_market_snapshot, signals
from ohlcv_fetcher import Bar


def sample(day, close=10, rv=1):
    return Bar(date(2026, 1, 1) + timedelta(days=day), 10, close+1, 9, close, 100, rvol_100=rv)


class SnapshotTests(unittest.TestCase):
    def test_render_handler_serves_site_and_advertises_live_api(self):
        # Exercise the production GET handler in memory without starting any polling jobs.
        class Connection:
            def __init__(self, path):
                self.request = io.BytesIO(f"GET {path} HTTP/1.0\r\n\r\n".encode())
                self.response = bytearray()

            def makefile(self, *args):
                return self.request

            def sendall(self, data):
                self.response.extend(data)

        with patch("live_server._LIVE_PAYLOAD", {"quotes": {}}):
            for path, expected in [
                ("/", b"assets/screener.js"),
                ("/assets/model.js", b"function filterRows"),
                ("/data/market.json", b'"breadth":'),
                ("/api/live", b'"quotes": {}'),
            ]:
                connection = Connection(path)
                LiveScreenerHandler(connection, ("127.0.0.1", 0), None)
                header, body = connection.response.split(b"\r\n\r\n", 1)
                self.assertIn(b"200 OK", header)
                self.assertIn(b"X-AMX-Live: 1", header)
                self.assertIn(expected, body)

    def test_breakout_needs_twenty_prior_highs(self):
        bars = [sample(i) for i in range(20)] + [sample(20, 12, 2)]
        self.assertEqual(signals(bars, 20), dict(advances=True, declines=False,
                                                high_volume=True, breakouts=True))
        self.assertFalse(signals(bars[1:], 19)["breakouts"])
        bars[-1].close = 11
        self.assertFalse(signals(bars, 20)["breakouts"])

    @patch("market_snapshot.company_names", return_value={})
    @patch("market_snapshot.load_cached_bars")
    def test_calendar_and_date_cutoff(self, load, names):
        bars = {"A": [sample(0), sample(2, 12, 3), sample(3, 20)],
                "B": [sample(1), sample(2, 9)], "OLD": [sample(1)]}
        load.side_effect = lambda symbol, _: bars[symbol]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "test.json"
            build_market_snapshot(output, dict.fromkeys(bars, 2000), {"NIFTY50": {"A"}}, date(2026, 1, 3))
            market = json.loads(output.read_text())
        self.assertEqual(market["trade_date"], "2026-01-03")
        self.assertEqual([r["symbol"] for r in market["stocks"]], ["A", "B"])
        self.assertEqual(market["stocks"][0]["history"], [10, None, 12])
        self.assertEqual(market["stocks"][0]["indices"], ["NIFTY50"])
        self.assertEqual(market["breadth"][-1], dict(advances=1, declines=1, high_volume=1, breakouts=0))
