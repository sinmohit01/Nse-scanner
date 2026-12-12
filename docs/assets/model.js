export const mainTabs = {
  all: 'All Stocks', red: 'Red Pause', pos: 'Green RVOL', w52: '52W High',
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
  all: 'mcap_cr', saved: 'mcap_cr', red: 'streak', pos: 'rvol', w52: 'distance',
  trig: 'change', uc: 'change', live: 'change', bulk: 'total_cr', smart: 'net_buy_cr', ipo: 'listing_date',
};

export const fields = {
  symbol: 'Stock', price: 'Price', change: 'Change %', trend: 'Trend (20D)', volume: 'Volume',
  rvol: 'RVOL', mcap_cr: 'Market Cap (Cr)', turnover_cr: 'Turnover (Cr)', streak: 'Streak',
  open: 'Open', high: 'High', low: 'Low', pause_age: 'Pause', entry_above: 'Entry', sl_below: 'Stop loss',
  sl_pct: 'SL %', peak_rvol: 'Peak RVOL', distance: 'From 52W high', w52_high: '52W high',
  trigger_high: 'Red high', status: 'Status', source: 'Setup', triggered_at: 'Triggered at',
  band_pct: 'Band', uc_status: 'Circuit', side: 'Side', repeat_days: 'Repeat', total_cr: 'Value (Cr)',
  buyers: 'Top clients', buy_cr: 'Buy (Cr)', sell_cr: 'Sell (Cr)', net_buy_cr: 'Net buy (Cr)',
  watp: 'Deal price', date: 'Deal date', listing_date: 'Listed', segment: 'Segment',
  qib_sub: 'QIB', gain: 'IPO return', issue_price: 'Issue price', listing_high: 'Listing high',
  post_ipo_high: 'IPO high', ipoDistance: 'From IPO high', total_sub: 'Subscription',
};
export const fieldHelp = {
  price: 'End-of-day close, or latest price for a quoted stock when the feed is active',
  change: 'Price change from the previous close',
  trend: 'Closing prices over the last 20 trading sessions',
  rvol: 'Volume relative to average volume, using up to 100 prior sessions',
  streak: 'Consecutive sessions with relative volume above 1×',
  gain: 'Return from the issue price, or the first available close if the issue price is unavailable',
  mcap_cr: 'Market capitalisation in ₹ crore',
  distance: 'Percentage below the 52-week high',
  repeat_days: 'Consecutive bulk deal sessions',
  status: 'Distance to the entry level or latest trigger status',
  watp: 'Weighted average trade price',
  qib_sub: 'Qualified institutional buyer subscription multiple',
  turnover_cr: 'Closing price × volume, in ₹ crore',
};
export const baseColumns = {
  all: 'symbol price change trend volume rvol mcap_cr',
  saved: 'symbol price change trend volume rvol mcap_cr',
  red: 'symbol price change trend pause_age rvol streak status distance',
  pos: 'symbol price change trend rvol streak distance turnover_cr',
  w52: 'symbol price change trend w52_high distance rvol streak',
  trig: 'symbol price change trend pause_age trigger_high rvol streak',
  uc: 'symbol price change uc_status band_pct rvol status distance',
  live: 'symbol price change source entry_above sl_below sl_pct triggered_at',
  bulk: 'symbol price change side repeat_days total_cr rvol buyers',
  smart: 'symbol date price net_buy_cr watp distance buyers',
  ipo: 'symbol listing_date price change qib_sub gain ipoDistance rvol',
};
const optional = {
  all: 'streak turnover_cr open high low',
  saved: 'streak turnover_cr open high low',
  red: 'entry_above sl_below sl_pct peak_rvol mcap_cr turnover_cr w52_high',
  pos: 'mcap_cr w52_high high low',
  w52: 'mcap_cr turnover_cr high low',
  trig: 'mcap_cr distance w52_high turnover_cr',
  uc: 'entry_above sl_below sl_pct mcap_cr streak trend high low',
  live: 'pause_age mcap_cr rvol streak distance trend',
  bulk: 'mcap_cr distance streak trend buy_cr sell_cr watp',
  smart: 'mcap_cr repeat_days trend',
  ipo: 'segment mcap_cr listing_high post_ipo_high issue_price total_sub trend streak',
};
export const columnOptions = key => (baseColumns[key] + ' ' + optional[key]).split(' ');

export const chips = {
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
  all: ['streak'], saved: ['streak'], red: ['streak','near','tight','focus','peak','triggered'],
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
  const active = hit => Object.hasOwn(quotes, hit.symbol);
  return {...feed, quotes, live_triggers:(feed.live_triggers || []).filter(active),
    uc_live_triggers:(feed.uc_live_triggers || []).filter(active), quoted_count:Object.keys(quotes).length};
}

const fromHigh = (price, high, fallback) =>
  price > 0 && high > 0 ? Math.min(0, (price / high - 1) * 100) : fallback;

export function buildSources(market, scan, ipo, feed, saved) {
  const stocks = market.stocks || [];
  const stockMap = new Map(stocks.map(r => [r.symbol, r]));
  const bySymbol = rows => new Map((rows || []).map(r => [r.symbol, r]));
  const red = bySymbol(scan.red_pause);
  const uc = bySymbol(scan.upper_circuit);
  const triggers = [
    ...(feed.live_triggers || []).map(r => ({ ...red.get(r.symbol), ...r, source: 'Red Pause' })),
    ...(feed.uc_live_triggers || []).map(r => ({ ...uc.get(r.symbol), ...r, source: 'Upper Circuit' })),
  ];
  const days = scan.bulk_deal_days?.length ? scan.bulk_deal_days :
    [{label: scan.bulk_deals_all?.[0]?.date || 'Latest', deals: scan.bulk_deals_all || []}];
  const lists = {
    all: stocks, red: scan.red_pause || [], pos: scan.positive_green || [], w52: scan.w52_breakouts || [],
    trig: scan.triggered_today || [], uc: scan.upper_circuit || [], live: triggers,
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
  const quote = q.ltp > 0 ? q : null;
  const close = row.close ?? row.today_close;
  const price = quote?.ltp ?? row.ltp ?? close;
  const daily = prev && last[0] === date && prev[1] > 0 && close > 0 ? (close/prev[1]-1)*100 : null;
  const change = quote?.chg_pct ?? row.chg_pct ?? daily;
  const base = row.issue_price > 0 ? row.issue_price : row.listing_close;
  const gain = base > 0 && price > 0 ? (price / base - 1) * 100 : row.gain_since_listing;
  const isUC = key === 'uc' || row.source === 'Upper Circuit';
  const entry = isUC ? q.orb_5m_high || row.orb_5m_high || null : row.entry_above;
  const stop = isUC ? q.orb_5m_low || row.orb_5m_low || null : row.sl_below;
  const sl = row.sl_pct ?? (entry && stop ? (entry-stop)/entry*100 : null);
  const code = isUC ? q.uc_live_status : q.live_status;
  const triggered = code === 'TRIGGERED' || code === 'UC_5M_TRIGGERED';
  const gap = entry && price ? (entry/price-1)*100 : null;
  const status = triggered ? 'Triggered' : code === 'SL_BREACHED' ? 'SL hit' :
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
    lines.push([row.snapshotDate || date, row.company_name, row.quoted ? 'Quote' : 'Snapshot',
      ...keys.map(k => typeof row[k] === 'number' ? +row[k].toFixed(4) : row[k])]);
  }
  return '\uFEFF' + lines.map(line => line.map(escapeCell).join(',')).join('\r\n');
}
