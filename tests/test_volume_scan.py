from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import live_server
from breakout_candles import IST, session_minutes
from volume_scan import first_volume, make_watch, merge_volume, volume_sweep

START = datetime(2026, 12, 15, 9, 15, tzinfo=IST)
DAY = '2026-12-15'
STOCK = dict(symbol='TEST', issue_size=10001, isin='INE123A01010')
SCAN = dict(trade_date='2026-12-14', volume_watch=dict(as_of='2026-12-14', stocks=[STOCK]))


def bar(i, vol, close=100, hi=101, lo=99):
    return [(START + timedelta(minutes=i)).isoformat(), 100, hi, lo, close, vol]


class VolumeTests(unittest.TestCase):
    def test_watch_uses_seven_market_days_and_exact_issue_size(self):
        dates = ['2026-12-' + str(d).zfill(2) for d in [3, 4, 7, 8, 9, 10, 11, 14]]
        history = {d: [] for d in dates}
        history[dates[0]] = ['OLD']
        history[dates[1]] = ['TEST', 'TEST']
        history[dates[-1]] = ['TEST', 'SMALL']
        history[DAY] = ['TODAY']
        symbols = ['OLD', 'TEST', 'TODAY', 'SMALL']
        caps = [{'Trade Date':'14 DEC 2026','Market Cap(Rs.)':str(10**10 + int(s!='SMALL')),
                 'Series':'EQ','Symbol':s,'Issue Size':'10,001'} for s in symbols]
        prices = [dict(TradDt=dates[-1], TckrSymb=s, ISIN=STOCK['isin'], SctySrs='EQ') for s in symbols]
        stock, = make_watch(dates, history, caps, prices)['stocks']
        self.assertEqual((stock['symbol'],stock['issue_size'],stock['bulk_days']), ('TEST',10001,2))
        del history[dates[2]]
        with self.assertRaises(ValueError):
            make_watch(dates, history, caps, prices)

    def test_round_up_replay_and_later_break_after_wick(self):
        rows = [bar(0,100), bar(1,1,hi=103), bar(2,10,102,103), bar(3,5,104,104)]
        def hit(minutes):
            return first_volume(STOCK, session_minutes(rows[::-1], START+timedelta(minutes=minutes)))
        self.assertIsNone(hit(1))
        self.assertEqual(hit(2)['volume_at'],'09:17')
        self.assertNotIn('range_at',hit(3))
        self.assertEqual(hit(4)['range_at'],'09:19')
        self.assertEqual(hit(4)['volume'],101)
        self.assertEqual(hit(4)['range_side'],'High')
        self.assertIsNone(first_volume(STOCK,session_minutes(rows[1:],START+timedelta(minutes=4))))

    def test_first_bar_threshold_and_same_bar_low(self):
        now = START + timedelta(minutes=3)
        run = lambda rows: volume_sweep(SCAN, now, lambda _: rows)['hits'][0]
        self.assertEqual(run([bar(0,101)])['volume_at'],'09:16')
        r = run([bar(0,40),bar(1,61,98,101,97)])
        self.assertEqual((r['volume_at'],r['range_at'],r['range_side']),('09:17','09:17','Low'))
        self.assertFalse(volume_sweep(SCAN,START,lambda _: self.fail()))
        self.assertFalse(volume_sweep(SCAN,now-timedelta(days=1),lambda _: self.fail()))

    def test_persistence_and_daily_rollover(self):
        hit = dict(symbol='A',volume_at='09:24',volume_price=91)
        new = dict(hit,volume_at='10:30',volume_price=105,range_at='10:32',range_side='High',range_price=106)
        snap = merge_volume(DAY,dict(day=DAY,hits=[hit]),dict(day=DAY,hits=[new]),dict(day=DAY,hits=[]))
        self.assertEqual(snap['hits'],[dict(new,**hit)])
        self.assertEqual(merge_volume('2026-12-16',snap)['hits'],[])
        with patch.object(live_server,'_LIVE_PAYLOAD',{'volume_scan':snap}), patch.object(live_server,'save_snapshot'):
            live_server._publish({'quotes':{}},{'trigger_date':DAY})
            self.assertEqual(live_server._LIVE_PAYLOAD['volume_scan'],snap)
