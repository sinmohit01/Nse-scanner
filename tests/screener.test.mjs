import test from 'node:test';
import assert from 'node:assert/strict';
import {buildSources, csvContent, filterRows, isFresh, parseIST, recentQuotes, rowData, sortRows}
  from '../docs/assets/model.js';

test('IST clock includes the date and distinguishes noon from midnight', () => {
  assert.equal(parseIST('03 Dec 2026, 12:01 AM IST'), Date.parse('2026-12-02T18:31:00Z'));
  const feed = {is_market_live:true, updated_ist:'03 Dec 2026, 12:01:00 PM IST'};
  assert.ok(isFresh(feed,Date.parse('2026-12-03T06:32:00Z')));
  assert.ok(!isFresh(feed,Date.parse('2026-12-03T06:42:00Z')));
  assert.ok(!isFresh({...feed,updated_ist:'unknown'}));
});

test('stale quotes cannot keep a trigger on the screen', () => {
  const feed = recentQuotes({max_age_seconds:180,quotes:{A:{received_at:20},B:{received_at:100}},
    live_triggers:[{symbol:'A'}], uc_live_triggers:[{symbol:'B'}]}, 200000);
  assert.deepEqual(Object.keys(feed.quotes),['B']);
  assert.equal(feed.live_triggers.length,0);
  assert.equal(feed.uc_live_triggers.length,1);
});

test('historical scan charts and daily returns stop at their scan date', () => {
  const stock = {symbol:'A', history:[100,110,250]};
  const context = {stockMap:new Map([['A',stock]]),feed:{},date:'2026-01-02',
    dates:['2026-01-01','2026-01-02','2026-01-03']};
  const row = rowData({symbol:'A',close:110},'red',context);
  assert.equal(row.points.length,2);
  assert.equal(row.price,110);
  assert.equal(Math.round(row.change),10);
});

test('live views keep setup data, watchlist prefers the full market and handles missing symbols', () => {
  const market = {stocks:[{symbol:'A',close:204}]};
  const scan = {red_pause:[{symbol:'A',pause_age:2,close:201,streak:3}]};
  const data = buildSources(market,scan,{}, {live_triggers:[{symbol:'A',ltp:209}]},new Set(['A','B']));
  assert.equal(data.lists.live[0].streak,3);
  assert.equal(data.lists.saved[0].close,204);
  assert.equal(data.lists.saved[1].missing,true);
});

test('combined filters, numeric sorting and CSV use the displayed rows', () => {
  const rows = [{symbol:'A',rvol:2,company_name:'A, Ltd',price:12},
    {symbol:'B',rvol:3,company_name:'=formula',price:5},{symbol:'C',rvol:null}];
  const result = sortRows(filterRows(rows,{rv:'2',min:'4'}),'price',1);
  assert.deepEqual(result.map(r=>r.symbol),['B','A']);
  assert.equal(filterRows(rows,{q:'ltd'}).length,1);
  assert.equal(sortRows(rows,'rvol',1).at(-1).symbol,'C');
  const csv = csvContent(result,['symbol','price','trend'],'2026-01-01');
  assert.equal(csv.split('\r\n').length,3);
  assert.match(csv,/"'=formula"/);
  assert.match(csv,/"A, Ltd"/);
  assert.doesNotMatch(csv,/Trend/);
});
