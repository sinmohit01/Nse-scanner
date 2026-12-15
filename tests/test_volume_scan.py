from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import live_server
from breakout_candles import IST, session_minutes
from volume_scan import candle_queue, first_volume, make_watch, merge_volume, volume_sweep

START = datetime(2026, 12, 15, 9, 15, tzinfo=IST)
DAY = '2026-12-15'
STOCK = dict(symbol='TEST', issue_size=10001, isin='INE123A01010')
SCAN = dict(trade_date='2026-12-14', volume_watch=dict(as_of='2026-12-14', stocks=[STOCK]))


def bar(i, vol, close=100, hi=101, lo=99):
    return [(START + timedelta(minutes=i)).isoformat(), 100, hi, lo, close, vol]


class VolumeTests(unittest.TestCase):
    def test_watch_uses_seven_market_days_and_exact_issue_size(self):
        dates = ['2026-12-' + str(d).zfill(2) for d in [3, 4, 7, 8, 9, 10, 11, 14]]
        history = {d: ['OTHER'] for d in dates}
        history[dates[0]] = ['OLD']
        history[dates[1]] = ['TEST', 'TEST']
        history[dates[-1]] = ['TEST', 'SMALL']
        history[DAY] = ['TODAY']
        symbols = ['OLD', 'TEST', 'TODAY', 'SMALL']
        caps = [{'Trade Date':'14 DEC 2026','Market Cap(Rs.)':str(10**10 + int(s!='SMALL')),
                 'Series':'EQ','Symbol':s,'Issue Size':'10,001'} for s in symbols]
        prices = [dict(TradDt=dates[-1], TckrSymb=s, ISIN=STOCK['isin'], SctySrs='EQ') for s in symbols]
        rows = {r['symbol']: r for r in make_watch(dates, history, caps, prices)['stocks']}
        self.assertEqual(set(rows), {'OLD', 'TEST', 'TODAY'})
        self.assertEqual((rows['TEST']['issue_size'], rows['TEST']['bulk_days']), (10001, 2))
        self.assertEqual(rows['TEST']['last_bulk'], dates[-1])
        self.assertIsNone(rows['OLD']['last_bulk'])
        self.assertTrue(rows['OLD']['bulk_complete'])
        self.assertIsNone(rows['TODAY']['last_bulk'])
        del history[dates[2]]
        incomplete = make_watch(dates, history, caps, prices)['stocks']
        self.assertEqual(len(incomplete), 3)
        self.assertFalse(any(r['bulk_complete'] for r in incomplete))

    def test_new_stocks_and_batch_fallback(self):
        stocks = [dict(STOCK, symbol=s, isin=s, last_bulk=None, bulk_days=0, bulk_complete=True)
                  for s in 'ABCDEFGHIJ']
        snap = dict(SCAN, volume_watch=dict(SCAN['volume_watch'], stocks=stocks))
        now = START + timedelta(minutes=1)
        volumes = {s['symbol']: 0 for s in stocks}
        volumes.update(I=1000, J=1200)
        sweep = volume_sweep(snap, now, lambda isin: [bar(0, 101 if isin == 'J' else 50)],
                             batch=lambda *_: volumes, limit=4)
        hit, = sweep['hits']
        self.assertEqual((hit['symbol'],hit['volume_at'],hit['last_bulk']), ('J','09:16',None))
        # A quote alone cannot generate an event. The candle has to confirm it.
        previous = {}
        seen = set()
        for _ in range(3):
            queue = candle_queue(stocks, {}, previous, 4)
            seen.update(s['symbol'] for s in queue)
            previous['cursor'] = queue[-1]['symbol']
        self.assertEqual(seen, set(volumes))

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

    def test_ten_percent_after_break_and_without_break(self):
        rows = [bar(0, 101), bar(1, 100, 102, 103), bar(2, 799, 104, 105), bar(3, 1), bar(4, 250)]
        def replay(data):
            return first_volume(STOCK, session_minutes(data, START+timedelta(minutes=5)))
        first = replay(rows[:3])
        self.assertNotIn('ten_at', first)  # 1000 shares is short of 10% of 10001.
        self.assertEqual(candle_queue([STOCK], {}, {'hits':[first]}, 1), [STOCK])
        hit = replay(rows)
        self.assertEqual((hit['volume_at'], hit['range_at'], hit['ten_at']), ('09:16','09:17','09:19'))
        self.assertEqual((hit['ten_price'], hit['ten_volume']), (100,1001))
        self.assertEqual(candle_queue([STOCK], {}, {'hits':[hit]}, 1), [])
        single = replay([bar(0, 1001)])
        self.assertEqual(single['ten_at'], single['volume_at'])
        self.assertNotIn('range_at', single)
        self.assertEqual(candle_queue([STOCK], {}, {'hits':[single]}, 1), [STOCK])
        exact = first_volume(dict(STOCK,issue_size=10000),session_minutes(rows,START+timedelta(minutes=3)))
        self.assertEqual(exact['ten_at'], '09:18')

    def test_ten_time_survives_merge_and_resets_on_next_session(self):
        hit = dict(symbol='TEST', volume_at='09:16', volume_price=100)
        both = dict(hit, ten_at='09:45', ten_price=104, ten_volume=1020, ten_pct=10.2)
        later = dict(both, ten_at='09:55',ten_price=105)
        for sequence in ((hit,both,later),(later,both,hit)):
            snapshot=merge_volume(DAY, *(dict(day=DAY,hits=[row]) for row in sequence))
            self.assertEqual(snapshot['hits'], [both])
            self.assertEqual(merge_volume('2026-12-16',snapshot)['hits'], [])

    def test_queue_prioritises_10_percent_after_price_break(self):
        universe = [dict(STOCK,symbol=s) for s in 'ABCDEFGH']
        prev = {'hits':[dict(symbol='H',range_at='09:24',volume_at='09:22')]}
        queue = candle_queue(universe, {'H':1001}, prev, 4)
        self.assertEqual(queue[0]['symbol'],'H')
