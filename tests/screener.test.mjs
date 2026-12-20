import test from 'node:test';
import assert from 'node:assert/strict';
import {buildSources, csvContent, filterRows, isFresh, needsScanRefresh, parseIST, recentQuotes, sessionTriggers, istDay, rowData, sortRows}
  from '../docs/assets/model.js';

test('IST clock includes the date and distinguishes noon from midnight', () => {
  assert.equal(parseIST('03 Dec 2026, 12:01 AM IST'), Date.parse('2026-12-02T18:31:00Z'));
  const feed = {is_market_live:true, updated_ist:'03 Dec 2026, 12:01:00 PM IST'};
  assert.ok(isFresh(feed,Date.parse('2026-12-03T06:32:00Z')));
  assert.ok(!isFresh(feed,Date.parse('2026-12-03T06:42:00Z')));
  assert.ok(!isFresh({...feed,updated_ist:'unknown'}));
});

test('only expired quotes disappear, trigger records remain', () => {
  const feed = recentQuotes({max_age_seconds:180,quotes:{A:{received_at:20},B:{received_at:100}},
    live_triggers:[{symbol:'A'}], uc_live_triggers:[{symbol:'B'}]}, 200000);
  assert.deepEqual(Object.keys(feed.quotes),['B']);
  assert.equal(feed.live_triggers.length,1);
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

test('same-day triggers survive an empty update, stale cache, restart and recross, then reset at IST midnight', () => {
  const day=istDay(Date.parse('2026-12-14T18:29:59Z'));
  const later=istDay(Date.parse('2026-12-14T18:30:00Z'));
  const red={symbol:'A',triggered_at:'11:07:02 AM IST',trigger_price:107};
  const recross={...red,triggered_at:'01:15:01 PM IST',trigger_price:114};
  const first=sessionTriggers(day,{trigger_date:day,live_triggers:[red]});
  const cache=JSON.parse(JSON.stringify(first));
  const feed=sessionTriggers(day,{},cache,{trigger_date:day,live_triggers:[recross],uc_live_triggers:[recross]});
  assert.deepEqual(feed.live_triggers,[red]);
  assert.deepEqual(feed.uc_live_triggers,[recross]);
  assert.deepEqual(sessionTriggers(later,feed).live_triggers,[]);
  assert.deepEqual(sortRows([recross,red],'triggered_at',1),[red,recross]);
});

test('trigger price, time and levels stay fixed while the live price can fall or expire', () => {
  const scan = {red_pause:[{symbol:'A',close:94,entry_above:110}], upper_circuit:[{symbol:'A'}]};
  const feed = {
    live_triggers:[{symbol:'A',trigger_price:102,ltp:102,entry_above:100,sl_below:96,triggered_at:'10:30 AM IST'}],
    uc_live_triggers:[{symbol:'A',trigger_price:104,ltp:104,orb_5m_high:103,orb_5m_low:95,triggered_at:'10:35 AM IST'}],
    quotes:{A:{ltp:92,chg_pct:-3,live_status:'SL_BREACHED',orb_5m_high:108,orb_5m_low:98}}
  };
  const {lists,stockMap}=buildSources({},scan,{},feed,new Set());
  const context={stockMap,dates:[],date:'2026-12-14',feed};
  const rows=lists.live.map(r=>rowData(r,'live',context));
  assert.deepEqual(rows.map(r=>[r.trigger_price,r.price,r.entry_above,r.sl_below]),[[102,92,100,96],[104,92,103,95]]);
  for (const key of ['red','uc']) {
    const row=rowData(lists[key][0],key,context);
    assert.equal(filterRows([row],{triggered:true}).length,1);
  }
  const stale=rowData(lists.live[0],'live',{...context,feed:{quotes:{}}});
  assert.equal(stale.price,null);
  assert.equal(stale.change,null);
  assert.equal(stale.quoted,false);
  assert.equal(stale.trigger_price,102);
  assert.equal(stale.triggered,true);
});

test('cached first detection and the verified breakout minute survive either refresh order', () => {
  const day='2026-12-14';
  const observed={trigger_date:day,live_triggers:[
    {symbol:'ROTO',triggered_at:'01:05 PM IST',trigger_price:80.12},
    {symbol:'IVALUE',triggered_at:'10:58 AM IST',trigger_price:325}
  ]};
  const candle={trigger_date:day,live_triggers:[
    {symbol:'ROTO',breakout_at:'12:23 PM IST',breakout_high:78.49,breakout_source:'Upstox 1m'},
    {symbol:'IVALUE',breakout_at:'09:15 AM IST',breakout_high:307.13,breakout_source:'Upstox 1m'},
    {symbol:'BBOX',breakout_at:'09:15 AM IST'}
  ]};
  for (const feeds of [[observed,candle],[candle,observed],[observed,candle,observed]]) {
    const rows=sortRows(sessionTriggers(day,...feeds).live_triggers,'breakout_at',1);
    assert.equal(rows.length,3);
    assert.equal(rows[0].breakout_at,'09:15 AM IST');
    assert.equal(rows[2].triggered_at,'01:05 PM IST');
    assert.equal(rows[2].breakout_at,'12:23 PM IST');
    assert.equal(rows[2].trigger_price,80.12);
    assert.equal(rows.find(r=>r.symbol==='BBOX').trigger_price,undefined);
    const csv=csvContent(rows,['symbol','breakout_at','triggered_at','trigger_price'],day);
    assert.match(csv,/Breakout .1m./);
    assert.match(csv,/12:23 PM IST.*01:05 PM IST.*80.12/);
  }
});

test('recorded opening range mismatch remains marked when a cached quote reappears',()=>{
  const day='2026-12-14';
  const event={symbol:'A',triggered_at:'11:56 AM IST',trigger_price:777,orb_5m_high:776,orb_5m_low:776};
  const cached={trigger_date:day,uc_live_triggers:[event]};
  const sweep={trigger_date:day,uc_live_triggers:[{...event,range_mismatch:true}]};
  const current=sessionTriggers(day,cached,sweep,cached);
  const {lists,stockMap}=buildSources({},{},{},current,new Set());
  const result=rowData(lists.live[0],'live',{dates:[],stockMap,date:day,feed:{quotes:{A:{ltp:780}}}});
  assert.equal(result.status,'Range mismatch');
});

test('a new closing scan refreshes open tabs even when quotes have stopped',()=>{
  const old={trade_date:'2026-12-11',updated_ist:'11 Dec 2026, 08:43 PM IST'};
  const fresh={trade_date:'2026-12-14',updated_ist:'14 Dec 2026, 08:45 PM IST'};
  const feed={is_market_live:false,scan_updated_ist:fresh.updated_ist};
  assert.ok(needsScanRefresh(feed,old,old,old));
  assert.ok(needsScanRefresh(feed,fresh,old,fresh));
  assert.ok(!needsScanRefresh(feed,fresh,fresh,fresh));
  assert.ok(!needsScanRefresh({updated_ist:fresh.updated_ist},old,old,old));
  assert.ok(!needsScanRefresh({scan_updated_ist:old.updated_ist},fresh,fresh,fresh));
  assert.ok(needsScanRefresh({scan_updated_ist:'14 Dec 2026, 09:04 PM IST'},fresh,fresh,fresh));
});

import {volumeSession} from '../docs/assets/model.js';
test('1% tab keeps all crossings and picks prior-session first three by break time only', () => {
  const day='2026-12-15', as_of='2026-12-14';
  const hits=['10:15','09:30','09:28','09:31',null,'09:20','11:00'].map((range_at,i)=>({
    symbol:'S'+i,last_bulk:i===5?'2026-12-10':as_of,range_at,volume_at:'09:17',volume_price:99,
  }));
  const snapshot=volumeSession(day,{day,as_of,hits,checked_at:'11:12:00'},{day,hits:[]});
  const rows=buildSources({},{},{},{volume_scan:snapshot},new Set()).lists.volume;
  assert.equal(rows.length,7);
  assert.equal(filterRows(rows,{volView:'pending'})[0].symbol,'S4');
  assert.deepEqual(filterRows(rows,{volView:'short'}).map(r=>r.symbol),['S1','S2','S3']);
  assert.equal(volumeSession('2026-12-16',snapshot).hits.length,0);
  const stock=rowData(hits[1],'volume',{stockMap:new Map(),dates:[],date:day,feed:{quotes:{S1:{ltp:90}}}});
  assert.equal(stock.price,99);
});

test('NSE Bulk Deal retains dates and distinguishes NEW from incomplete history', () => {
  const day='2026-12-15', as_of='2026-12-14';
  const hits=[
    {symbol:'A',last_bulk:as_of,bulk_days:1,bulk_complete:true},
    {symbol:'B',last_bulk:null,bulk_days:0,bulk_complete:true},
    {symbol:'C',last_bulk:null,bulk_days:0,bulk_complete:false}
  ].map(r=>({...r,volume_at:'09:18'}));
  const feed={volume_scan:volumeSession(day,{day,as_of,hits})};
  const rows=buildSources({},{},{},feed,new Set()).lists.volume;
  assert.deepEqual(rows.map(r=>r.last_bulk),[as_of,'NEW','Unavailable']);
  assert.deepEqual(filterRows(rows,{deals:'new'}).map(r=>r.symbol),['B']);
  assert.deepEqual(filterRows(rows,{deals:'prior'}).map(r=>r.symbol),['A']);
  const csv=csvContent(rows,['symbol','last_bulk'],day);
  assert.match(csv,/NSE Bulk Deal/);
  assert.match(csv,/"B","NEW"/);
});

test('combined tab requires both thresholds and preserves independent times across reloads', () => {
  const day='2026-12-15';
  const one={symbol:'A',volume_at:'09:20',volume_price:91,bulk_complete:true,bulk_days:0};
  const ten={...one,ten_at:'10:10',ten_price:101,ten_volume:10001,ten_pct:10.01};
  const only={...one,symbol:'B',range_at:'09:22'};
  const same={...ten,symbol:'C',ten_at:'09:20',last_bulk:'2026-12-11',bulk_days:1};
  const snapshot=volumeSession(day,{day,hits:[one,only]},{day,hits:[ten,same]},
    {day,hits:[{...ten,ten_at:'10:12',ten_price:102}]},{day,hits:[one]});
  const lists=buildSources({},{},{},{volume_scan:snapshot},new Set()).lists;
  assert.equal(lists.volume.length,3);
  assert.deepEqual(lists.both.map(r=>r.symbol),['A','C']);
  assert.equal(lists.both[0].last_bulk,'NEW');
  assert.equal(lists.both[0].ten_at,'10:10');
  const context={stockMap:new Map(),dates:[],date:day,feed:{quotes:{A:{ltp:120}}}};
  assert.equal(rowData(lists.both[0],'both',context).price,101);
  assert.equal(rowData(lists.both[0],'volume',context).price,91);
  assert.match(csvContent(lists.both,['symbol','volume_at','ten_at'],day),/"A","09:20","10:10"/);
  assert.equal(volumeSession('2026-12-16',snapshot).hits.length,0);
});

test('morning breaks require a separate first break 1–10 minutes after 1% by 10:30 IST', () => {
  const day='2026-12-18';
  const hit = (symbol,volume_at,range_at,range_side='High') =>
    ({symbol,volume_at,range_at,range_side,bulk_complete:true,bulk_days:0});
  const hits=[
    hit('OPEN','09:16','09:17'),
    {...hit('HOUR','09:55','10:05','Low'),last_bulk:'2026-12-17',bulk_days:1},
    hit('LIMIT','10:30','10:40'),
    hit('LATE','10:31','10:32'),
    hit('SLOW','09:50','10:01'),
    {...hit('SAME','09:50','09:50'),ten_at:'10:28'},
    hit('EARLY','09:30','09:29'),
    hit('PENDING','09:30',null),
    hit('INVALID','09:59','09:61'),
    hit('NODIRECTION','09:35','09:38',null),
  ];
  const listsFor = volume_scan => buildSources({},{},{},{volume_scan},new Set()).lists;
  const snapshot=volumeSession(day,{day,hits},{day,hits:[
    {symbol:'HOUR',volume_at:'09:55'},hit('SAME','09:50','09:51'),
  ]});
  const lists=listsFor(snapshot);
  assert.deepEqual(lists.morning.map(r=>r.symbol),['OPEN','HOUR','LIMIT']);
  assert.deepEqual(lists.morning.map(r=>r.last_bulk),['NEW','2026-12-17','NEW']);
  assert.deepEqual(filterRows(lists.morning,{volView:'Low'}).map(r=>r.symbol),['HOUR']);
  assert.equal(lists.volume.length,hits.length);
  assert.deepEqual(lists.both.map(r=>r.symbol),['SAME']);
  const next=volumeSession(day,snapshot,{day,hits:[hit('PENDING','09:30','09:32')]});
  assert.equal(listsFor(next).morning.length,4);
  assert.equal(listsFor(volumeSession('2026-12-21',next)).morning.length,0);
});
