export const mainTabs = {
  all: 'All Stocks', volume: '1% Volume', both: '1% + 10%', red: 'Red Pause', pos: 'Green RVOL', w52: '52W High',
  trig: 'Breakouts', uc: 'Upper Circuit', live: 'Live Triggers',
};
export const sections = { screener: 'Stock Screener', bulk: 'Bulk Deals', ipo: 'IPO Tracker', saved: 'Watchlist' };
export const metrics = {
  advances: ['Advances', 'up', 'green', 'Closed above the previous close'],
  declines: ['Declines', 'down', 'red', 'Closed below the previous close'],
  high_volume: ['High Volume', 'volume', 'violet', 'Relative volume of at least 2×'],
  breakouts: ['20D Breakouts', 'zap', 'gold', 'Closed above the highest high of the previous 20 sessions'],
};
export const defaults = {
  volume: 'volume_at', both: 'ten_at', all: 'mcap_cr', saved: 'mcap_cr', red: 'streak', pos: 'rvol', w52: 'distance',
  trig: 'change', uc: 'change', live: 'breakout_at', bulk: 'total_cr', smart: 'net_buy_cr', ipo: 'listing_date',
};

export const fields = {
  ten_at: '10% time (IST)', ten_price: 'Price at 10%', ten_pct: 'Volume at 10% (%)', ten_volume: 'Shares at 10%',
  volume_at: '1% time (IST)', volume_price: 'Price at 1%', volume_pct: 'Shares traded %',
  range_at: 'Break time', range_side: 'Break', range_price: 'Break close',
  bulk_days: 'Bulk days', last_bulk: 'NSE Bulk Deal', issue_size: 'Issued shares',
  symbol: 'Stock', price: 'Price', change: 'Change %', trend: 'Trend (20D)', volume: 'Volume',
  rvol: 'RVOL', mcap_cr: 'Market Cap (Cr)', turnover_cr: 'Turnover (Cr)', streak: 'Streak',
  open: 'Open', high: 'High', low: 'Low', pause_age: 'Pause', entry_above: 'Entry', sl_below: 'Stop loss',
  sl_pct: 'SL %', peak_rvol: 'Peak RVOL', distance: 'From 52W high', w52_high: '52W high',
  trigger_high: 'Red high', status: 'Status', source: 'Setup', breakout_at: 'Breakout (1m)',
  triggered_at: 'Detected', trigger_price: 'At detection', breakout_high: 'Breakout bar high', opening_high: 'First 5m high', opening_low: 'First 5m low',
  band_pct: 'Band', uc_status: 'Circuit', side: 'Side', repeat_days: 'Repeat', total_cr: 'Value (Cr)',
  buyers: 'Top clients', buy_cr: 'Buy (Cr)', sell_cr: 'Sell (Cr)', net_buy_cr: 'Net buy (Cr)',
  watp: 'Deal price', date: 'Deal date', listing_date: 'Listed', segment: 'Segment',
  qib_sub: 'QIB', gain: 'IPO return', issue_price: 'Issue price', listing_high: 'Listing high',
  post_ipo_high: 'IPO high', ipoDistance: 'From IPO high', total_sub: 'Subscription',
};
export const fieldHelp = {
  ten_at: 'End of the first completed minute when cumulative volume reached 10% of issued shares',
  ten_price: 'Close of the 10% crossing minute',
  ten_pct: 'Cumulative traded volume as a percentage of issued shares at the 10% crossing',
  ten_volume: 'Total shares traded since 09:15 at the end of the 10% crossing minute',
  volume_at: 'End of the first completed minute with at least 1% of issued shares traded, from 09:15 IST',
  volume_price: 'Close of the first 1% minute',
  volume_pct: 'Cumulative volume as a percentage of issued shares at the first crossing',
  range_at: 'First minute close beyond the running day high or low, at or after 1% (IST)',
  last_bulk: 'Latest NSE bulk deal in the prior 7 trading sessions. NEW means no deal was reported in those sessions.',
  bulk_days: 'Distinct NSE bulk deal dates in the preceding seven sessions',
  price: 'End-of-day close, or latest price for a quoted stock when the feed is active',
  change: 'Price change from the previous close',
  trend: 'Closing prices over the last 20 trading sessions',
  rvol: 'Volume relative to average volume, using up to 100 prior sessions',
  streak: 'Consecutive sessions with relative volume above 1×',
  gain: 'Return from the issue price, or the first available close if the issue price is unavailable',
  mcap_cr: 'Market capitalisation in ₹ crore',
  distance: 'Percentage below the 52-week high',
  repeat_days: 'Consecutive bulk deal sessions',
  breakout_at: 'Start of the first completed 1-minute candle that reached the entry level (IST)',
  breakout_high: 'High of the breakout minute. This does not identify the trade price.',
  trigger_price: 'First saved live quote for this setup',
  triggered_at: 'Time of the first saved live quote that triggered this setup (IST)',
  status: 'Distance to the entry level or latest trigger status',
  watp: 'Weighted average trade price',
  qib_sub: 'Qualified institutional buyer subscription multiple',
  turnover_cr: 'Closing price × volume, in ₹ crore',
};
export const baseColumns = {
  both: 'symbol volume_at ten_at last_bulk volume_price ten_price range_side range_at mcap_cr',
  volume: 'symbol volume_at range_at range_side last_bulk ten_at volume_price volume_pct mcap_cr',
  all: 'symbol price change trend volume rvol mcap_cr',
  saved: 'symbol price change trend volume rvol mcap_cr',
  red: 'symbol price change trend pause_age rvol streak status distance',
  pos: 'symbol price change trend rvol streak distance turnover_cr',
  w52: 'symbol price change trend w52_high distance rvol streak',
  trig: 'symbol price change trend pause_age trigger_high rvol streak',
  uc: 'symbol price change uc_status band_pct rvol status distance',
  live: 'symbol breakout_at triggered_at trigger_price price change source entry_above sl_below sl_pct status',
  bulk: 'symbol price change side repeat_days total_cr rvol buyers',
  smart: 'symbol date price net_buy_cr watp distance buyers',
  ipo: 'symbol listing_date price change qib_sub gain ipoDistance rvol',
};
const optional = {
  both: 'ten_pct ten_volume volume_pct bulk_days range_price issue_size trend',
  volume: 'ten_price ten_pct ten_volume bulk_days range_price issue_size trend',
  all: 'streak turnover_cr open high low',
  saved: 'streak turnover_cr open high low',
  red: 'entry_above sl_below sl_pct peak_rvol mcap_cr turnover_cr w52_high',
  pos: 'mcap_cr w52_high high low',
  w52: 'mcap_cr turnover_cr high low',
  trig: 'mcap_cr distance w52_high turnover_cr',
  uc: 'entry_above sl_below sl_pct mcap_cr streak trend high low',
  live: 'breakout_high opening_high opening_low pause_age mcap_cr rvol streak distance trend',
  bulk: 'mcap_cr distance streak trend buy_cr sell_cr watp',
  smart: 'mcap_cr repeat_days trend',
  ipo: 'segment mcap_cr listing_high post_ipo_high issue_price total_sub trend streak',
};
export const columnOptions = key => (baseColumns[key] + ' ' + optional[key]).split(' ');

export const chips = {
  recentBulk: ['Deal last session', r => r.recentBulk],
  multipleBulk: ['Bulk deals on 2+ days', r => r.bulk_days >= 2],
  streak: ['Streak ≥ 3D', r => r.streak >= 3],
  near: ['Within 10% of 52W high', r => r.distance != null && r.distance >= -10],
  tight: ['SL < 5%', r => r.sl_pct != null && r.sl_pct < 5],
  focus: ['Mid/small · SL < 5%', r => r.is_mid_small && r.sl_pct != null && r.sl_pct < 5],
  peak: ['Mid/small · Peak RVOL ≥ 10×', r => r.is_mid_small && r.peak_rvol >= 10],
  triggered: ['Triggered only', r => r.triggered],
  repeat: ['Repeated deals', r => r.repeat_days >= 2],
  institutional: ['Institutional only', r => r.is_institutional],
  ipoHigh: ['Within 3% of IPO high', r => r.ipoDistance != null && r.ipoDistance >= -3],
  above: ['Above listing high', r => r.listing_high > 0 && r.price >= r.listing_high],
  qib: ['QIB ≥ 50×', r => r.qib_sub >= 50],
  positive: ['Positive IPO return', r => r.gain > 0],
};

export const filtersFor = {
  both: ['recentBulk','multipleBulk'], volume: ['recentBulk','multipleBulk'], all: ['streak'], saved: ['streak'], red: ['streak','near','tight','focus','peak','triggered'],
  live: ['streak','near','tight'], pos: ['streak','near'], w52: ['streak'], trig: ['streak','near'],
  uc: ['streak','near','triggered'], bulk: ['repeat','streak','near'], smart: ['repeat','institutional','near'],
  ipo: ['ipoHigh','above','qib','positive','streak'],
};

export function parseIST(stamp) {
  // The quote producers write "03 Dec 2026, 05:36:00 PM IST".
  const match = /^(\d+) (\w+) (\d{4}), (\d+):(\d+)(?::(\d+))? (AM|PM) IST$/.exec(stamp);
  if (!match) return NaN;
  const [,day,mon,year,h,m,s,period] = match;
  const month = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ').indexOf(mon);
  if (month < 0) return NaN;
  return Date.UTC(+year, month, +day, h % 12 + (period === 'PM' ? 12 : 0), +m - 330, +(s || 0));
}

// The quote clock can tick all day without a change to the closing scan.
export function needsScanRefresh(feed, scan, market, ipo) {
  const announced = parseIST(feed?.scan_updated_ist);
  const loaded = parseIST(scan?.updated_ist) || 0;
  return announced > loaded || (announced === loaded &&
    (market?.trade_date !== scan?.trade_date || ipo?.trade_date !== scan?.trade_date));
}

export function isFresh(feed, now = Date.now()) {
  const age = now - parseIST(feed?.updated_ist);
  const maxAge = feed?.max_age_seconds || 600;
  return Boolean(feed?.is_market_live && age >= -60000 && age < maxAge * 1000);
}

// Render refreshes symbols in rolling batches. GitHub snapshots have one feed timestamp.
export function recentQuotes(feed, now = Date.now()) {
  if (!feed.max_age_seconds) return feed;
  const fresh = q => q && now / 1000 - q.received_at < feed.max_age_seconds;
  const quotes = Object.fromEntries(Object.entries(feed.quotes || {}).filter(([,q]) => fresh(q)));
  return {...feed, quotes, quoted_count:Object.keys(quotes).length};
}

// A price can expire in minutes. A recorded breakout stays until the IST date changes.
export const istDay = (now = Date.now()) => new Date(now + 330 * 60000).toISOString().slice(0,10);
export function triggerTime(value) {
  const match = /^(\d{1,2}):(\d{2})(?::(\d{2}))? (AM|PM) IST$/.exec(value);
  if (!match) return null;
  const [,h,m,s,period] = match;
  return (+h % 12 + (period==='PM'?12:0))*3600 + (+m)*60 + +(s || 0);
}

export function sessionTriggers(day, ...snapshots) {
  const result = {trigger_date:day, live_triggers:[], uc_live_triggers:[]};
  for (const bucket of ['live_triggers', 'uc_live_triggers']) {
    const first = new Map();
    for (const snapshot of snapshots) {
      if (snapshot?.trigger_date !== day || !Array.isArray(snapshot[bucket])) continue;
      for (const event of snapshot[bucket]) {
        if (!event?.symbol) continue;
        const time = triggerTime(event.triggered_at);
        const minute = triggerTime(event.breakout_at);
        if (time == null && minute == null) continue;
        const prior = first.get(event.symbol);
        if (!prior) { first.set(event.symbol,event); continue; }
        const earlier = time != null && time < (triggerTime(prior.triggered_at) ?? Infinity);
        const merged = {...(earlier ? event : prior)};
        const candle = minute != null && minute < (triggerTime(prior.breakout_at) ?? Infinity) ? event : prior;
        // A cached live detection must not mask subsequently verified candle data.
        if (candle.breakout_at) {
          merged.breakout_at = candle.breakout_at;
          merged.breakout_source = candle.breakout_source;
          merged.breakout_high = candle.breakout_high;
        }
        for (const flag of ['range_mismatch','gap_excluded','opening_high','opening_low']) {
          if (prior[flag] || event[flag]) merged[flag] = prior[flag] || event[flag];
        }
        first.set(event.symbol,merged);
      }
    }
    result[bucket] = [...first.values()];
  }
  return result;
}

const fromHigh = (price, high, fallback) =>
  price > 0 && high > 0 ? Math.min(0, (price / high - 1) * 100) : fallback;

// Volume events have their own clock and survive a quote outage.
export function volumeSession(day, ...snapshots) {
  const hits = new Map();
  let meta = {};
  for (const snap of snapshots) {
    if (snap?.day !== day || !Array.isArray(snap.hits)) continue;
    if ((snap.checked_at || '') >= (meta.checked_at || '')) meta = snap;
    for (const event of snap.hits) {
      if (!event?.symbol || !/^\d{2}:\d{2}$/.test(event.volume_at)) continue;
      const old = hits.get(event.symbol);
      const first = {...(!old || event.volume_at < old.volume_at ? event : old)};
      if (event.bulk_complete || (event.last_bulk && !first.bulk_complete)) {
        first.bulk_complete = event.bulk_complete;
        first.last_bulk = event.last_bulk;
        first.bulk_days = event.bulk_days;
      }
      // Candle sweeps may fill the 10% and range times in either order.
      const ten = [old,event].filter(r => r?.ten_at && r.ten_at >= first.volume_at)
        .sort((a,b)=>a.ten_at.localeCompare(b.ten_at))[0];
      if (ten) Object.assign(first, {ten_at:ten.ten_at, ten_price:ten.ten_price,
        ten_volume:ten.ten_volume, ten_pct:ten.ten_pct});
      const br = !old?.range_at || (event.range_at && event.range_at < old.range_at) ? event : old;
      hits.set(event.symbol, br.range_at ? {...first, range_at:br.range_at, range_side:br.range_side,
        range_price:br.range_price} : first);
    }
  }
  return {...meta, day, hits:[...hits.values()]};
}

// Use the first recorded break, even when it occurred on the crossing candle.
// A later move cannot turn a same-minute break into a qualifying signal.
function morningBreak({volume_at, range_at, range_side}) {
  const minutes = time => /^\d{2}:[0-5]\d$/.test(time)
    ? Number(time.slice(0,2))*60 + Number(time.slice(3)) : NaN;
  const crossing = minutes(volume_at);
  const gap = minutes(range_at) - crossing;
  return crossing >= 9*60+16 && crossing <= 10*60+30 && gap >= 1 && gap <= 10
    && (range_side==='High' || range_side==='Low');
}

function volumeRows(snapshot) {
  if (!snapshot) return [];
  const early = snapshot.hits.filter(r=>r.last_bulk && r.last_bulk===snapshot.as_of && r.range_at && r.range_at<='10:30')
    .sort((a,b)=>a.range_at.localeCompare(b.range_at) || b.bulk_days-a.bulk_days || a.symbol.localeCompare(b.symbol))
    .slice(0,3);
  return snapshot.hits.map(r=>({
    ...r, recentBulk:!!r.last_bulk && r.last_bulk===snapshot.as_of, shortlist:early.includes(r),
    last_bulk:r.last_bulk || (r.bulk_complete && r.bulk_days===0 ? 'NEW' : 'Unavailable'),
  }));
}

export function buildSources(market, scan, ipo, feed, saved) {
  const stocks = market.stocks || [];
  const stockMap = new Map(stocks.map(r => [r.symbol, r]));
  const bySymbol = rows => new Map((rows || []).map(r => [r.symbol, r]));
  const red = bySymbol(scan.red_pause);
  const uc = bySymbol(scan.upper_circuit);
  const redHits = bySymbol(feed.live_triggers);
  const ucHits = bySymbol(feed.uc_live_triggers);
  const triggers = [
    ...(feed.live_triggers || []).map(r => ({ ...red.get(r.symbol), ...r, source: 'Red Pause' })),
    ...(feed.uc_live_triggers || []).map(r => ({ ...uc.get(r.symbol), ...r, source: 'Upper Circuit' })),
  ];
  const days = scan.bulk_deal_days?.length ? scan.bulk_deal_days :
    [{label: scan.bulk_deals_all?.[0]?.date || 'Latest', deals: scan.bulk_deals_all || []}];
  const volume = volumeRows(feed.volume_scan);
  const lists = {
    volume, morning: volume.filter(morningBreak),
    both: volume.filter(r=>r.volume_at && r.ten_at && r.ten_at >= r.volume_at),
    all: stocks, red: (scan.red_pause || []).map(r=>({...r,hit:redHits.get(r.symbol)})), pos: scan.positive_green || [], w52: scan.w52_breakouts || [],
    trig: scan.triggered_today || [], uc: (scan.upper_circuit || []).map(r=>({...r,hit:ucHits.get(r.symbol)})), live: triggers,
    ipo: ipo.ipos || [], smart: scan.bulk_deals || [], ...Object.fromEntries(days.map((d,i) => ['day'+i,d.deals])),
  };
  const lookup = bySymbol([...days.flatMap(d => d.deals), ...lists.smart, ...lists.trig, ...lists.uc, ...lists.pos, ...lists.red]);
  const listings = bySymbol(lists.ipo);
  lists.saved = [...saved].map(symbol => {
    if (stockMap.has(symbol)) return stockMap.get(symbol);
    if (lookup.has(symbol)) return {...lookup.get(symbol), snapshotDate:scan.trade_date};
    if (listings.has(symbol)) return {...listings.get(symbol), snapshotDate:ipo.trade_date};
    return {symbol, missing:true};
  });
  return {lists, days, stockMap};
}

export function rowData(row, key, context) {
  const {stockMap, dates, feed} = context;
  const date = row.snapshotDate || context.date;
  const stock = stockMap.get(row.symbol);
  const end = dates.findLastIndex(d => d <= date) + 1;
  const history = stock?.history?.slice(0, end) || [];
  const points = history.flatMap((value,i) => value == null ? [] : [[dates[i], value]]);
  const last = points.at(-1);
  const prev = points.at(-2);
  const q = feed.quotes?.[row.symbol] || {};
  const quote = key !== 'volume' && key !== 'both' && q.ltp > 0 ? q : null;
  const close = row.close ?? row.today_close;
  const live = key === 'live';
  const hit = live ? row : row.hit;
  const price = key === 'both' ? row.ten_price : key === 'volume' ? row.volume_price : quote?.ltp ?? (live ? null : row.ltp ?? close);
  const daily = prev && last[0] === date && prev[1] > 0 && close > 0 ? (close/prev[1]-1)*100 : null;
  const change = quote?.chg_pct ?? (live ? null : row.chg_pct ?? daily);
  const base = row.issue_price > 0 ? row.issue_price : row.listing_close;
  const gain = base > 0 && price > 0 ? (price / base - 1) * 100 : row.gain_since_listing;
  const isUC = key === 'uc' || row.source === 'Upper Circuit';
  const entry = isUC ? hit?.orb_5m_high || q.orb_5m_high || null : hit?.entry_above ?? row.entry_above;
  const stop = isUC ? hit?.orb_5m_low || q.orb_5m_low || null : hit?.sl_below ?? row.sl_below;
  const sl = hit?.sl_pct ?? row.sl_pct ?? (entry && stop ? (entry-stop)/entry*100 : null);
  const code = isUC ? q.uc_live_status : q.live_status;
  const triggered = !!hit || code === 'TRIGGERED' || code === 'UC_5M_TRIGGERED';
  const gap = entry && price ? (entry/price-1)*100 : null;
  const belowStop = quote && stop > 0 && (isUC ? price < stop : price <= stop);
  const belowEntry = quote && entry > 0 && price < entry;
  const status = hit?.range_mismatch ? 'Range mismatch' : hit?.gap_excluded ? 'Gap above 5%' :
    code === 'WAITING_RANGE' && !hit ? 'Waiting for range' :
    live ? (!quote ? 'Quote unavailable' : belowStop ? 'At/below SL' :
    belowEntry ? 'Below entry' : 'Triggered') :
    hit && belowStop ? 'Triggered · SL hit' : hit && belowEntry ? 'Triggered · Below entry' :
    triggered ? 'Triggered' : code === 'SL_BREACHED' ? 'SL hit' :
    code === 'FORMING_5M' ? 'Forming 5m' : gap > 0 ? gap.toFixed(1)+'% away' :
      isUC && !entry ? 'Wait 9:15' : 'Watching';
  return {
    ...row, price, change, gain, status, triggered, gap, points, quoted: Boolean(quote),
    company_name: row.company_name || stock?.company_name || '',
    indices: row.indices ?? stock?.indices ?? [],
    distance: fromHigh(price, row.w52_high, row.pct_from_52w),
    ipoDistance: fromHigh(price, row.post_ipo_high, row.pct_from_ipo_high),
    entry_above: entry, sl_below: stop, sl_pct: sl,
  };
}

export function filterRows(rows, f) {
  const query = (f.q || '').trim().toLowerCase();
  const [min, max] = (f.cap || '').split('-').map(Number);
  return rows.filter(r => {
    if (query && ![r.symbol, r.company_name, r.buyers].some(s => s?.toLowerCase().includes(query))) return false;
    if (f.index && !r.indices?.includes(f.index)) return false;
    if (f.cap && !(r.mcap_cr >= min && (!max || r.mcap_cr < max))) return false;
    if (f.rv && !(r.rvol != null && (f.rv === 'low' ? r.rvol < 1 : r.rvol >= +f.rv))) return false;
    if (f.age && r.pause_age !== +f.age) return false;
    if (f.signal && !r.signals?.includes(f.signal)) return false;
    if (f.deals==='new' && r.last_bulk!=='NEW') return false;
    if (f.deals==='prior' && !(r.bulk_days > 0)) return false;
    if (f.volView==='short' && !r.shortlist) return false;
    if (f.volView==='confirmed' && !r.range_at) return false;
    if (f.volView==='pending' && r.range_at) return false;
    if (f.volView==='High' && r.range_side!=='High') return false;
    if (f.volView==='Low' && r.range_side!=='Low') return false;
    if (f.source && r.source !== f.source) return false;
    if (f.segment && r.segment !== f.segment) return false;
    if (f.days && !(r.days_listed <= +f.days)) return false;
    if (f.direction === 'up' && !(r.change > 0)) return false;
    if (f.direction === 'down' && !(r.change < 0)) return false;
    if (f.min && !(r.price >= +f.min)) return false;
    if (f.max && !(r.price != null && r.price <= +f.max)) return false;
    return Object.entries(chips).every(([name, [,test]]) => !f[name] || test(r));
  });
}

export function sortRows(rows, field, dir) {
  const key = field === 'status' ? 'gap' : field;
  return rows.sort((a,b) => {
    const x = a[key], y = b[key];
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    if (key === 'triggered_at' || key === 'breakout_at') return (triggerTime(x) - triggerTime(y)) * dir;
    if (key === 'date') return (Date.parse(x) - Date.parse(y)) * dir;
    return (typeof x === 'string' ? x.localeCompare(y) : x-y) * dir;
  });
}

export function csvContent(rows, columns, date) {
  function escapeCell(value) {
    let text = String(value ?? '');
    if (typeof value === 'string' && /^[\s]*[=+\-@]/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  }
  const keys = columns.filter(k => k !== 'trend');
  const lines = [['Scan date','Company','Price source', ...keys.map(k => fields[k])]];
  for (const row of rows) {
    lines.push([row.snapshotDate || date, row.company_name, row.volume_at ? 'Upstox 1m close' : row.quoted ? 'Quote' : row.triggered_at || row.breakout_at ? 'Unavailable' : 'Snapshot',
      ...keys.map(k => typeof row[k] === 'number' ? +row[k].toFixed(4) : row[k])]);
  }
  return '\uFEFF' + lines.map(line => line.map(escapeCell).join(',')).join('\r\n');
}
