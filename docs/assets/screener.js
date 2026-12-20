import {
  mainTabs, sections, metrics, defaults, fields, fieldHelp, baseColumns, columnOptions, chips,
  filtersFor, isFresh, needsScanRefresh, parseIST, recentQuotes, istDay, sessionTriggers, volumeSession, buildSources, rowData, filterRows, sortRows, csvContent,
} from './model.js?v=volume4';
import { icon } from './icons.js';

const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;')
  .replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');
const format = new Intl.NumberFormat('en-IN');
const decimal = new Intl.NumberFormat('en-IN', {minimumFractionDigits:2, maximumFractionDigits:2});
const money = n => n == null ? '—' : '₹' + decimal.format(n);
const shortDate = d => d ? new Date(d+'T00:00:00Z').toLocaleDateString('en-GB',
  {timeZone:'UTC',year:'numeric',month:'short',day:'2-digit'}) : 'Unavailable';
const pct = v => (v > 0 ? '+' : '') + v.toFixed(2) + '%';
const tone = v => v > 0 ? 'green' : v < 0 ? 'red' : 'muted';
const priceFields = ['price','trigger_price','breakout_high','opening_high','opening_low','open','high','low','entry_above','sl_below','w52_high','trigger_high','issue_price','listing_high','post_ipo_high','watp'];
const colors = ['violet','gold','sky','green','rose'];
const PAGE_SIZE = 25;
const emptyFeed = { quotes:{}, live_triggers:[], uc_live_triggers:[] };
let market = {}, scan = {}, ipo = {}, feed = emptyFeed, useApi = false, busy = false, ready = false;
let sources, rows = [], matched = [], page = 1, filters = {}, sortKey, sortDir, bulkDay = 'day0';
let tab, group, key, date, audioCtx, fetching, timer, currentRow, chartDays = 20;
let selectedColumns = [], lastPrices = new Map();
const errors = new Set();
const navIcons = { screener: 'grid', bulk:'layers', ipo:'rocket', saved:'star' };
const saved = new Set(read('amx_watchlist', []));
const triggerKey = 'amx_daily_triggers';
let historyToday = sessionTriggers(istDay(), read(triggerKey, null));
const volumeTab = () => tab==='volume' || tab==='both';
let allVolume = false;
const morningView = () => tab==='volume' && !allVolume;
const scanList = id => sources.lists[id==='volume' && !allVolume ? 'morning' : id];
const volumeKey = 'amx_volume_session';
let volumeToday = volumeSession(istDay(), read(volumeKey, null));
let sound = false, nextScanCheck = 0;
let textSize = +read('nse_portal_font', 1);
let compact = read('amx_compact', false);

function read(name, fallback) {
  try { return JSON.parse(localStorage.getItem(name)) ?? fallback; } catch { return fallback; }
}
function save(name, value) {
  try { localStorage.setItem(name, JSON.stringify(value)); }
  catch { toast('Storage unavailable. Changes will last for this visit.'); }
}
function toast(message) {
  $('toast').textContent = message;
  $('toast').classList.add('visible');
  clearTimeout(timer);
  timer = setTimeout(() => $('toast').classList.remove('visible'), 2700);
}
function applyPrefs() {
  document.documentElement.style.fontSize = 16 * textSize + 'px';
  document.body.classList.toggle('compact', compact);
}
function btn(action, label, glyph, extra = '', iconOnly = false) {
  return `<button class="btn ${extra} ${iconOnly ? 'icon' : ''}" data-do="${action}" title="${esc(label)}" aria-label="${esc(label)}">${glyph ? icon(glyph) : ''}${iconOnly ? '' : esc(label)}</button>`;
}
function star(symbol) {
  const on = saved.has(symbol);
  return `<button class="star ${on ? 'on' : ''}" data-save="${esc(symbol)}" aria-pressed="${on}" aria-label="${on?'Remove':'Save'} ${esc(symbol)} ${on?'from':'to'} watchlist" title="${on?'Remove from':'Add to'} watchlist">${icon('star',17)}</button>`;
}
function inGroup(id) {
  return Object.hasOwn(mainTabs,id) ? 'screener' : id;
}
function route() {
  let id = location.hash.slice(1) || (location.pathname.endsWith('/ipo.html') ? 'ipo' : 'all');
  allVolume = id==='volume-all';
  if (allVolume) id='volume';
  if (!Object.hasOwn(mainTabs,id) && !['ipo','bulk','saved'].includes(id)) id = 'all';
  tab = id;
  group = inGroup(tab);
  bulkDay = 'day0';
  resetView();
}
function resetView() {
  key = tab === 'bulk' && bulkDay === 'smart' ? 'smart' : tab;
  filters = {};
  page = 1;
  sortKey = morningView() ? 'range_at' : defaults[key];
  sortDir = key === 'live' ? 1 : -1;
  selectedColumns = getColumns();
  if (!selectedColumns.includes(sortKey)) { sortKey='symbol'; sortDir=1; }
  $('results').scrollLeft = 0;
  $('results').scrollTop = 0;
  if ($('modal').open) $('modal').close();
  if (ready) render();
}
function getColumns() {
  const savedCols = read('amx_columns_' + key,null);
  if (Array.isArray(savedCols) && savedCols.includes('symbol')) {
    if (key==='live' && !read('amx_breakout_columns',false)) {
      if (savedCols.includes('triggered_at')) savedCols.push('breakout_at');
      save('amx_columns_live',savedCols);
      save('amx_breakout_columns',true);
    }
    return columnOptions(key).filter(c => savedCols.includes(c));
  }
  const cols = baseColumns[key].split(' ');
  if (['red','uc'].includes(key) && read('nse_show_levels',0)) cols.push('entry_above','sl_below','sl_pct');
  return cols;
}

// Paths use real daily observations. Each SVG has a unique local fill gradient.
function spark(values, color, id, big = false) {
  if (values.length < 2) return '<span class="muted">—</span>';
  const width = big ? 144 : 100, height = big ? 54 : 30;
  const low = Math.min(...values), high = Math.max(...values);
  const points = values.map((v,i) => [i * width / (values.length-1),
    high === low ? height/2 : 3 + (high-v)/(high-low)*(height-6)]);
  const coord = ([x,y]) => x.toFixed(2)+' '+y.toFixed(2);
  const d = 'M' + points.map(coord).join(' L');
  const area = `<path d="${d} L${width} ${height+3} H0Z" fill="url(#${id})"/>
    <path d="${d}" stroke="currentColor" stroke-width="${big ? 1.9 : 1.65}" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke" fill="none"/>`;
  return `<svg aria-hidden="true" class="spark ${color}" viewBox="-1 0 ${width+2} ${height+4}" preserveAspectRatio="none">
    <defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1">
      <stop stop-color="currentColor" stop-opacity="${big ? .28 : .18}"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/>
    </linearGradient></defs>${area}</svg>`;
}
function summary() {
  if (tab === 'all' && market.breadth?.length) {
    $('summary').innerHTML = Object.entries(metrics).map(([signal,[label,glyph,color,desc]]) => {
      const values = market.breadth.map(day => day[signal]);
      const count = values.at(-1);
      const detail = ['advances','declines'].includes(signal) ?
        (count / market.stocks.length * 100).toFixed(1)+'% of stocks' :
        signal === 'high_volume' ? 'RVOL ≥ 2×' : 'Above 20D high';
      return `<button data-signal="${signal}" class="card ${color}" title="${desc}. Chart shows counts over ${values.length} trading sessions." aria-pressed="${filters.signal===signal}">
        <span class="card-label">${icon(glyph,19)}${label}</span>
        <strong>${format.format(count)}</strong>
        <span class="card-sub">${detail}</span>
        ${spark(values, color,'card-'+signal, true)}
      </button>`;
    }).join('');
    return;
  }
  if (volumeTab()) {
    const v = volumeToday, hits = scanList(tab), matches = sources.lists.both;
    const both = tab==='both';
    const checked = v.checked_at ? 'Scan '+esc(v.checked_at)+' IST · '+format.format(v.checked)+'/'+format.format(v.total)+' screened' : 'Waiting for today’s scan';
    const morning = morningView();
    const breaks = side => {
      const n = hits.filter(r => r.range_side === side).length;
      return n+' '+side.toLowerCase()+(morning ? '' : ' break'+(n===1?'':'s'));
    };
    const views = `<div class="seg volume-views" role="group" aria-label="1% volume view">
      <a href="#volume" ${morning?'aria-current="page"':''}>Morning breaks · ${sources.lists.morning.length}</a>
      <a href="#volume-all" ${morning?'':'aria-current="page"'}>All 1% · ${v.hits.length}</a>
    </div>`;
    $('summary').innerHTML = `<div class="volume-info">
      <div class="volume-line">${both ? '<strong>1% + 10% volume</strong>' : views}
        ${both ? `<a class="volume-link" href="#volume-all">All 1% hits · ${v.hits.length}</a>` : `<a class="volume-link" href="#both">1% + 10% · ${matches.length}</a>`}
        <span class="sky">${hits.filter(r=>r.bulk_complete && r.bulk_days===0).length} NEW</span>
        <span class="green">${breaks('High')}</span><span class="red">${breaks('Low')}</span>
        <span class="vol-time">${checked}</span></div>
      ${matches.length && !both && !morning ? `<a href="#both" class="volume-names">Reached both · ${matches.map(r=>esc(r.symbol)).join(' · ')}</a>` : ''}
      ${morning ? '<p><strong>1% of issued shares traded by 10:30 IST.</strong> First 1m close beyond the day’s high or low 1–10 minutes later. Same-minute breaks excluded.</p>' : ''}
      <p>${both ? 'Only stocks that reached both volume levels today. 10% volume does not confirm an NSE bulk deal.' : 'NSE above ₹1,000 Cr. NEW = no bulk deal in 7 prior sessions.'} Candle close times in IST. Scans may lag.</p>
      </div>`;
    return;
  }
  const notes = {
    red: 'One to three sessions after a red candle with elevated volume. Track the distance to entry or show entry and stop levels in Columns.',
    pos: 'Stocks that closed above their open and previous close on higher than average volume.',
    w52: 'Green RVOL stocks closing within 3% of their 52-week high.',
    uc: 'Stocks that reached a 20% upper circuit. The next session’s opening range uses the first 5 minutes from 9:15 AM IST.',
    trig: 'Stocks that cleared a previous red pause high during the scan session.',
    live: 'Breakout is the first crossing minute from Upstox. Detected is the first saved live quote. Times are IST. A dash means the time or price is unavailable.',
    saved: 'Star a stock in any scan to save it in this browser.',
    ipo: 'Listed IPOs from the past year. Returns use the issue price when available, otherwise the first available closing price.',
    bulk: 'Transactions by deal date. Price and RVOL use the '+shortDate(scan.trade_date)+' scan. Smart Money shows filtered net purchases of at least ₹5 Cr.',
  };
  $('summary').innerHTML = notes[tab] ? `<p class="note">${icon('info',16)}${notes[tab]}</p>` : '';
}

function header() {
  $('title').textContent = sections[group];
  document.title = sections[group] + ' · AMX';
  $('nav').innerHTML = Object.entries(sections).map(([id, label]) =>
    `<a href="#${id === 'screener' ? 'all' : id}" ${group === id ? 'aria-current="page"' : ''}>${icon(navIcons[id],17)}${id === 'screener' ? 'Screener' : label}${id==='saved' && saved.size ? `<small>${saved.size}</small>` : ''}</a>`).join('');
  const light = document.documentElement.dataset.theme === 'light';
  const fresh = isFresh(feed);
  const volumeAge = Date.now() - Date.parse(volumeToday.day+'T'+volumeToday.checked_at+'+05:30');
  const volumeFresh = (volumeToday.minute_checks ?? volumeToday.checked) > 0 && volumeAge >= 0 && volumeAge < 180000 &&
    volumeToday.checked_at < '15:31:00';
  const feedText = volumeTab() ? (volumeFresh?'1m candles':'Volume snapshot') : fresh?'Live quotes':'EOD snapshot';
  $('utilities').innerHTML = `<button class="feed ${(volumeTab() ? volumeFresh : fresh) ? 'fresh':''}" data-do="feed" title="Quote source and update times"><i></i>${feedText}</button>
    <span class="sep"></span>
    ${btn('sound',sound?'Mute breakout alerts':'Enable breakout sound',sound?'sound':'mute','flat',true)}
    ${btn('theme','Switch to '+(light?'dark':'light')+' mode',light?'moon':'sun','flat',true)}
    ${btn('settings','Display settings','settings','flat',true)}`;
  $('actions').innerHTML = `<button class="date" data-do="feed" title="Scan date and data source">${icon('calendar',16)}${shortDate(date)}</button>
    ${btn('refresh','Refresh data','refresh',busy?'busy':'',true)}
    ${btn('csv','Export CSV','download','primary')}`;
  document.querySelector('[data-do="refresh"]').disabled = busy;
  document.querySelector('[data-do="csv"]').disabled = !matched.length;
  $('warnings').innerHTML = errors.size ? `<div class="warning">${icon('info',17)} ${esc([...errors].join(', '))} unavailable. Showing the latest loaded data. <button data-do="refresh">Retry</button></div>` : '';
  const hits = sources.lists.live;
  $('alerts').innerHTML = hits.length && tab !== 'live' ?
    `<a href="#live">${icon('zap')} ${hits.length} ${hits.length===1?'trigger':'triggers'} today · ${esc(hits.slice(0,5).map(t=>t.symbol).join(', '))} ${icon('right',16)}</a>` : '';
  $('foot').innerHTML = `<span>NSE · ${volumeTab() ? 'Upstox · Completed 1m candles' : fresh ? 'Live prices marked with a green dot' : 'End-of-day data'} · ${shortDate(date)}</span><button data-do="feed">${icon('info',15)} Data sources</button>`;
}

function tabs() {
  let html = '';
  if (group === 'screener') {
    html = Object.entries(mainTabs).map(([id, label]) => `<a href="#${id}" ${id===tab?'aria-current="page"':''}>${id==='live'?icon('zap',15):''}${label}<small>${format.format(scanList(id).length)}</small></a>`).join('');
  } else if (tab === 'bulk') {
    html = [...sources.days.map((d,i) => ['day'+i, d.label]), ['smart','Smart Money']].map(([id,label]) =>
      `<button data-day="${id}" aria-pressed="${bulkDay===id}">${esc(label)}<small>${sources.lists[id].length}</small></button>`).join('');
  } else if (tab === 'ipo') {
    html = [['','All IPOs'],['Mainboard','Mainboard'],['SME','SME']].map(([id,label]) =>
      `<button data-segment="${id}" aria-pressed="${(filters.segment||'')===id}">${label}<small>${rows.filter(r => !id || r.segment===id).length}</small></button>`).join('');
  }
  const before = $('tabs').scrollLeft;
  $('tabs').innerHTML = html;
  $('tabs').scrollLeft = before;
  const active = $('tabs').querySelector('[aria-current], [aria-pressed=true]');
  if (active && (active.offsetLeft < before || active.offsetLeft+active.offsetWidth > before+$('tabs').clientWidth))
    $('tabs').scrollLeft = active.offsetLeft - 16;
}

const options = {
  index: ['All Indices', ...[50,100,200,500].map(n => ['NIFTY'+n,'Nifty '+n])],
  cap: ['Market Cap',['1000-5000','Small · ₹1–5K Cr'],['1000-20000','Mid & small · ₹1–20K Cr'],
    ['5000-20000','Mid · ₹5–20K Cr'],['20000-50000','Large · ₹20–50K Cr'],['50000-','Mega · ₹50K+ Cr']],
  rv: ['RVOL',['low','RVOL < 1×'],...[1,2,3,5,10].map(n => [n,'RVOL ≥ '+n+'×'])],
  age: ['Pause age',...[1,2,3].map(n => [n,n+'D pause'])],
  days: ['Last 1Y',[180,'Last 6M'],[90,'Last 90D'],[30,'Last 30D']],
  deals: ['NSE Bulk Deal',['new','NEW only'],['prior','With bulk deal']],
  volView: ['All 1% hits',['confirmed','Confirmed breaks'],['High','High breaks'],['Low','Low breaks'],['pending','Awaiting break'],['short','First 3 breaks by 10:30']],
  source: ['All triggers',['Red Pause','Red Pause'],['Upper Circuit','Upper Circuit']],
  direction: ['Any change',['up','Gainers'],['down','Losers']],
};
function select(name, extra='') {
  const [title,...pairs] = name==='volView' && morningView()
    ? ['All breaks', ...options.volView.slice(1).filter(([value])=>['High','Low'].includes(value))]
    : options[name];
  const value = filters[name] || '';
  const list = [['',title],...pairs];
  const label = list.find(p=>String(p[0])===value)?.[1] || title;
  return `<label class="select ${extra} ${value ? 'filtered' : ''}"><span>${label}</span>${icon('chevron',15)}<select name="${name}" aria-label="${title}">${list.map(([v,text]) =>
    `<option value="${v}" ${value===String(v)?'selected':''}>${text}</option>`).join('')}</select></label>`;
}
function quickFilters() {
  if (key==='both') return ['deals','cap','index'];
  if (key==='volume') return ['volView','deals','cap','index'];
  const list = key==='ipo' ? ['days'] : ['index'];
  if (key==='red' || key==='trig') list.push('age');
  if (key==='live') list.push('source','age');
  list.push('cap');
  if (key!=='smart') list.push('rv');
  return list;
}
function toolbar() {
  const placeholder = tab==='bulk' ? 'Search stocks or clients' : 'Search stocks...';
  $('tools').innerHTML = `<label class="search">${icon('search',18)}<input type="search" id="search" autocomplete="off" aria-label="${placeholder}" placeholder="${placeholder}" value="${esc(filters.q)}"><kbd>/</kbd></label>
    <div class="quick row">${quickFilters().map(id => select(id)).join('')}</div>
    ${btn('filters','Filters','sliders', 'filter-btn')}
    ${btn('columns','Columns','columns','columns-btn')}`;
}
function activeFilters() {
  const quick = quickFilters();
  const labels = [];
  for (const [name,value] of Object.entries(filters)) {
    if (!value || name==='q' || name==='segment') continue;
    let label = chips[name]?.[0];
    if (options[name]) label = options[name].slice(1).find(p => String(p[0])===value)?.[1];
    if (name==='signal') label = metrics[value][0];
    if (name==='min') label = 'Price ≥ ₹'+value;
    if (name==='max') label = 'Price ≤ ₹'+value;
    labels.push(`<button class="tag ${quick.includes(name)?'mobile-only':''}" data-clear="${name}">${esc(label)} ${icon('close',14)}</button>`);
  }
  const active = Object.values(filters).some(Boolean);
  $('active').innerHTML = active ? `<strong>${format.format(matched.length)} results</strong>${labels.join('')}<button class="link" data-do="reset">Clear all</button>` : '';
  document.querySelector('.filter-btn')?.classList.toggle('filtered',!!labels.length);
  for (const el of document.querySelectorAll('[data-signal]')) el.setAttribute('aria-pressed',filters.signal===el.dataset.signal);
}

function identity(r) {
  const name = r.snapshotDate && r.snapshotDate!==date ? 'As of '+shortDate(r.snapshotDate) :
    r.company_name || (r.missing ? 'Outside latest scan' : r.indices?.[0]?.replace('NIFTY','Nifty ') || 'NSE');
  const color = colors[[...r.symbol].reduce((sum,s) => sum+s.charCodeAt(0),0)%colors.length];
  return `<span class="avatar ${color}">${esc(r.symbol[0])}</span>
    <span class="identity"><b>${esc(r.symbol)}</b><span title="${esc(name)}">${esc(name)}</span></span>`;
}
function valueCell(r,k,i) {
  const v = r[k];
  if (k==='trend') {
    const points = r.points.slice(-20).map(p=>p[1]);
    return spark(points,tone(points.at(-1)-points[0]),'spark'+i);
  }
  if (k==='breakout_at' && r.range_mismatch) return '<span class="gold" title="The recorded entry differs from the first five-minute range">Range mismatch</span>';
  if (k==='breakout_at' && r.gap_excluded) return '<span class="gold">Gap above 5%</span>';
  if (v == null || v === '' || (k==='mcap_cr' && !v)) return '<span class="muted">—</span>';
  if (k==='ten_at') return `<strong class="volume-clock ten-clock">${esc(v)}</strong>`;
  if (k==='ten_volume') return format.format(v);
  if (k==='volume_at') return `<strong class="volume-clock">${esc(v)}</strong>`;
  if (k==='ten_price' || k==='volume_price' || k==='range_price') return money(v);
  if (k==='volume_pct' || k==='ten_pct') return decimal.format(v)+'%';
  if (k==='issue_size') return format.format(v);
  if (k==='range_side') return `<b class="${v==='High'?'green':'red'}">${esc(v)}</b>`;
  if (k==='last_bulk') {
    if (v==='NEW') return '<span class="new-bulk" title="No NSE bulk deal in the previous 7 trading sessions">NEW</span>';
    if (v==='Unavailable') return '<span class="muted" title="Incomplete bulk deal history">Unavailable</span>';
    return `<span title="${esc(shortDate(v))}">${esc(shortDate(v).slice(0,6))}</span>`;
  }
  if (k==='price') {
    const last = lastPrices.get(r.symbol);
    const tick = r.quoted && last && last!==v ? (v > last?'tick-up':'tick-down') : '';
    return `<span class="price ${tick}" title="${r.quoted?'Latest quote':'End of day'}">${r.quoted?'<i></i>':''}${money(v)}</span>`;
  }
  if (priceFields.includes(k)) return money(v);
  if (['change','gain'].includes(k)) return `<span class="change ${tone(v)}">${v?icon(v>0?'arrowUp':'arrowDown',14):''}${pct(v)}</span>`;
  if (k==='rvol') {
    const bars = Array.from({length:8},(_,j) => `<i class="${j < Math.min(8,Math.round(v*3)) ? 'lit' : ''}"></i>`).join('');
    return `<span class="rv ${v>=2?'violet':''}">${v.toFixed(2)}×<span class="meter" aria-hidden="true">${bars}</span></span>`;
  }
  if (k==='volume') return `<span title="${format.format(v)} shares">${v>=1e7?(v/1e7).toFixed(2)+' Cr':v>=1e5?(v/1e5).toFixed(2)+' L':format.format(v)}</span>`;
  if (k==='mcap_cr') return '₹'+format.format(Math.round(v));
  if (k.endsWith('_cr')) return money(v);
  if (['pause_age','streak','repeat_days'].includes(k)) return `<span title="${esc(r.repeat_dates?.join(', ') || r.red_date)}">${v}D</span>`;
  if (['distance','ipoDistance'].includes(k)) return `<span class="${v>=-3?'green':''}">${v.toFixed(2)}%</span>`;
  if (k==='status') {
    const color = v.includes('SL') ? 'red' : v==='Quote unavailable' ? 'muted' :
      ['Range mismatch','Gap above 5%'].includes(v) || v.includes('Below entry') ? 'gold' :
      r.triggered ? 'green' : r.gap>0 && r.gap<=1.5 ? 'gold' : 'muted';
    return `<span class="${color}">${esc(v)}</span>`;
  }
  if (k==='listing_date') return shortDate(v);
  if (k==='side') return `<span class="${v==='BUY'?'green':v==='SELL'?'red':'muted'}">${esc(v)}</span>`;
  if (k==='buyers') return `<span class="client" title="${esc(v)}">${esc(v)}</span>`;
  if (['sl_pct','band_pct'].includes(k)) return format.format(v)+'%';
  if (['qib_sub','total_sub','peak_rvol'].includes(k)) return format.format(v)+'×';
  return esc(v);
}

function table() {
  matched = sortRows(filterRows(rows,filters),sortKey,sortDir);
  const count = matched.length, pages = Math.ceil(count/PAGE_SIZE);
  page = Math.max(1,Math.min(pages,page));
  const start = (page-1)*PAGE_SIZE;
  const visible = matched.slice(start,start+PAGE_SIZE);
  activeFilters();
  document.querySelector('[data-do="csv"]').disabled = !count;
  const sort = sortDir===1 ? 'ascending' : 'descending';
  $('head').innerHTML = `<tr>${selectedColumns.map(k => {
    const label = morningView() && k==='volume_at' ? '1% time' : fields[k];
    const name = k===sortKey ? sort : 'sort';
    return `<th scope="col" class="c-${k}" ${k===sortKey?'aria-sort="'+sort+'"':''} title="${esc(fieldHelp[k]||label)}">
      ${k==='trend' ? label : `<button data-sort="${k}">${label}${icon(name,14)}</button>`}</th>`;
  }).join('')}<th scope="col" aria-label="Stock details"></th></tr>`;
  $('body').innerHTML = visible.map((r,i) => `<tr data-row="${start+i}">
    <td class="c-symbol"><div class="row">${star(r.symbol)}<button class="stock" data-open="${start+i}">${identity(r)}</button></div></td>
    ${selectedColumns.slice(1).map(k => `<td class="c-${k}">${valueCell(r,k,i)}</td>`).join('')}
    <td class="more">${icon('right',17)}</td></tr>`).join('');
  $('empty').hidden = !!count;
  if (!count) {
    const empty = rows.length===0;
    const text = !empty ? 'No stocks match these filters' : key==='saved' ? 'Your watchlist is empty' :
      key==='both' ? (volumeToday.checked ? 'No stocks have reached both volume levels today' : 'Waiting for today’s completed candles') :
      morningView() && volumeToday.hits.length ? 'No 1% stocks match the morning break rule' :
      key==='volume' ? (volumeToday.checked ? 'No 1% crossings recorded today' : 'Waiting for today’s completed candles') :
      key==='live' ? 'No triggers recorded today' : key==='smart' ? 'No qualifying Smart Money deals' : 'No stocks in this scan';
    const action = !empty ? btn('reset','Reset filters') :
      morningView() && volumeToday.hits.length ? '<a href="#volume-all" class="btn">View all 1% hits</a>' :
      (key==='live' || volumeTab()) ? btn('refresh','Refresh quotes','refresh') :
      key==='smart' ? '<button class="btn" data-day="day0">See all deals</button>' :
        '<a class="btn" href="#all">Browse all stocks</a>';
    $('empty').innerHTML = `${icon(key==='saved'?'star':key==='live'?'zap':'search',28)}<h3>${text}</h3>${action}`;
  }
  $('pages').innerHTML = count ? `<span>${format.format(start+1)}–${format.format(start+visible.length)} of ${format.format(count)} stocks</span>
    <div class="row"><button class="btn icon" data-do="prev" aria-label="Previous page" ${page<=1?'disabled':''}>${icon('left',16)}</button>
    ${page} / ${pages}<button class="btn icon" data-do="next" aria-label="Next page" ${page>=pages?'disabled':''}>${icon('right',16)}</button></div>` : '';
}

function render(fromPoll = false) {
  const fresh = isFresh(feed);
  const currentFeed = {...historyToday, volume_scan:volumeToday, quotes:fresh ? feed.quotes : {}};
  sources = buildSources(market, scan, ipo, currentFeed, saved);
  date = volumeTab() ? volumeToday.day : key==='live' ? historyToday.trigger_date : key==='ipo' ? ipo.trade_date : ['all','saved'].includes(key) ? market.trade_date || scan.trade_date :
    key==='bulk' ? sources.days[Number(bulkDay.slice(3))]?.date || scan.trade_date : scan.trade_date;
  const context = {stockMap:sources.stockMap, dates:market.dates || [], date:key==='bulk'?scan.trade_date:date, feed:currentFeed};
  const list = scanList(tab==='bulk'?bulkDay:tab) || [];
  rows = list.map(row => rowData(row,key,context));
  header();
  summary();
  tabs();
  if (!fromPoll) toolbar();
  table();
  lastPrices = new Map(rows.filter(r=>r.quoted).map(r => [r.symbol,r.price]));
}

function show(title, content, mode='', footer='') {
  const el = $('modal');
  el.className = mode;
  el.innerHTML = `<div class="modal-head"><h2 id="modalTitle">${title}</h2>${btn('close','Close','close','flat',true)}</div>
    <div class="modal-body">${content}</div>${footer?`<div class="modal-foot">${footer}</div>`:''}`;
  el.showModal();
}
const check = (name, label, checked, disabled=false) =>
  `<label class="checkbox"><input type="checkbox" name="${name}" ${checked?'checked':''} ${disabled?'disabled':''}>${esc(label)}</label>`;
function showFilters() {
  const labels = {index:'Index',direction:'Price change',days:'Listing period',source:'Trigger type'};
  const controls = (volumeTab() ? quickFilters() : [...quickFilters(),'direction']).map(name =>
    `<div class="field">${labels[name] || options[name][0]}${select(name)}</div>`).join('');
  const checks = filtersFor[key].map(name => check(name,chips[name][0],filters[name])).join('');
  const number = (name,label) => `<label class="field">${label} (₹)<input type="number" min="0" step="any" name="${name}" placeholder="Any" value="${esc(filters[name])}"></label>`;
  show('Filters',`<form id="filter-form"><div class="filter-grid">${controls}${number('min','Min price')}${number('max','Max price')}</div>
    ${morningView()?'<p>Price filters use the 1% candle close.</p>':key==='volume'?'<p>First 3 uses previous-session bulk deals and the earliest confirmed breaks by 10:30 IST. Price filters use the 1% candle close.</p>':key==='both'?'<p>Price filters use the 10% candle close. NEW means no bulk deal in the prior 7 sessions.</p>':''}
    <h3>Quick filters</h3>${checks}
    ${tab==='all' ? `<h3>Market activity</h3><select name="signal" aria-label="Market activity"><option value="">All stocks</option>${Object.entries(metrics).map(([id,[title]])=>`<option value="${id}" ${id===filters.signal?'selected':''}>${title}</option>`).join('')}</select>` : ''}
    </form>`,'',btn('reset','Reset filters')+'<button form="filter-form" class="btn primary">Apply filters</button>');
}
function showColumns() {
  show('Table columns',`<div class="column-list">${columnOptions(key).map(c => check(c,fields[c],selectedColumns.includes(c),c==='symbol')).join('')}</div>`,
    '',btn('defaults','Restore defaults')+btn('apply-cols','Apply columns',null,'primary'));
}
function showFeed() {
  const source = String(feed.source||'Unavailable').replaceAll('_',' ');
  show('Market data',`<dl class="facts">
    <dt>Market close data</dt><dd>${shortDate(market.trade_date)}</dd>
    <dt>Strategy scans</dt><dd>${shortDate(scan.trade_date)}</dd>
    <dt>Scan updated</dt><dd>${esc(scan.updated_ist || 'Unavailable')}</dd>
    <dt>Daily target</dt><dd>By 9 PM IST on trading days</dd>
    <dt>IPO tracker</dt><dd>${shortDate(ipo.trade_date)}</dd>
    <dt>1% volume scan</dt><dd>${esc(volumeToday.checked_at || 'Waiting')} · IST</dd>
    <dt>Volume coverage</dt><dd>${format.format(volumeToday.checked || 0)} screened · ${format.format(volumeToday.minute_checks || 0)} candle checks</dd>
    <dt>Quote feed</dt><dd>${useApi?'Server API':'Static snapshot'}</dd>
    <dt>Source</dt><dd>${esc(source)}</dd>
    <dt>Last quote update</dt><dd>${esc(feed.updated_ist || 'Unavailable')}</dd>
    <dt>Quoted symbols</dt><dd>${feed.quoted_count || 0} / ${feed.total_watched || 0}</dd>
    </dl><p>${isFresh(feed)?'A green dot identifies a quote from the active feed. Live Triggers keeps the first recorded quote and the verified breakout minute.':'Quotes are inactive or expired. Scans show closing prices. Today’s triggers remain in the list without a live price.'}</p>
    <p>1% Volume uses TradingView batch volumes to prioritise stocks. The batch can be delayed by 15 minutes. Only completed Upstox candles confirm a crossing. The timestamp marks the first crossing minute’s close, even if the alert appears later.</p>
    <p>Market data comes from the cached NSE daily files. The screener covers stocks above ₹${format.format(scan.min_mcap_cr || 1000)} Cr with available prices. The cards chart daily counts for this group over the last 30 trading sessions.</p>
    <p>RVOL compares volume with up to 100 previous sessions. Shorter histories use available averages. Charts show unadjusted cached closes. Data can be delayed.</p>`);
}
function showSettings() {
  show('Display settings',`<h3>Text size</h3><div class="seg">${[.92,1,1.08].map((v,i)=>
    `<button data-size="${v}" aria-pressed="${v===textSize}">${['Small','Default','Large'][i]}</button>`).join('')}</div>
    <h3>Table density</h3><div class="seg"><button data-compact="0" aria-pressed="${!compact}">Comfortable</button>
      <button data-compact="1" aria-pressed="${compact}">Compact</button></div>
    <p>Press <kbd>/</kbd> to search and <kbd>Esc</kbd> to close a panel. Your watchlist and preferences stay in this browser.</p>`);
}

function openStock(r) {
  currentRow = r;
  chartDays = 20;
  const metrics = columnOptions(key).filter(k=>!['symbol','price','change','trend'].includes(k) && r[k]!=null);
  const chart = r.points.length > 1 ? `<div class="chart-head"><h3>Closing price</h3><div class="seg">
    ${[5,20,60].map(n=>`<button data-range="${n}" aria-pressed="${chartDays===n}">${n}D</button>`).join('')}</div></div>
    <div id="chart"></div>` : '<p>No price history available for this stock.</p>';
  const more = key==='bulk' || key==='smart' ? '<div id="deals"></div>' : '';
  const tv = 'https://www.tradingview.com/chart/?symbol=NSE%3A'+encodeURIComponent(r.symbol);
  show(esc(r.symbol),`<div class="company">${esc(r.company_name)}<div>${esc(r.indices.join(' · '))}</div></div>
    ${volumeTab() ? `<div class="quote">${money(r.price)}</div><span class="muted">${key==='both'?'10%':'1%'} minute close · ${esc(key==='both'?r.ten_at:r.volume_at)} IST · ${format.format(key==='both'?r.ten_volume:r.volume)} shares traded</span>${chart}` : `<div class="quote">${money(r.price)} ${valueCell(r,'change')}</div>
    <span class="muted">${esc(r.quoted?feed.updated_ist:key==='live'?'Live quote unavailable':shortDate(r.snapshotDate || (key==='bulk'?scan.trade_date:date))+' · Close')}</span>${chart}`}
    <dl class="facts">${metrics.map(k=>`<dt>${fields[k]}</dt><dd>${valueCell(r,k)}</dd>`).join('')}</dl>${more}`,
    'drawer',`<span id="save-slot">${star(r.symbol)}</span><a class="btn primary" href="${tv}" target="_blank" rel="noopener">TradingView ${icon('external',16)}</a>`);
  if ($('chart')) drawChart();
  if (more) loadDeals(r);
}

async function loadDeals(r) {
  const el = $('deals');
  try {
    const history = await getJSON('data/bulk_history.json');
    const transactions = (history.days?.[date]||[]).filter(d => d.symbol===r.symbol);
    if (!transactions.length) return;
    el.innerHTML = `<h3>Transactions · ${shortDate(date)}</h3>${transactions.map(d =>
      `<div class="deal">${esc(d.client)}<div class="${d.side==='BUY'?'green':'red'}">${esc(d.side)} · ${format.format(d.qty)} × ${money(d.price)}</div></div>`).join('')}`;
  } catch { el.textContent='Transaction details unavailable.'; }
}

function drawChart() {
  const points = currentRow.points.slice(-chartDays);
  const values = points.map(p=>p[1]);
  const min = Math.min(...values), max = Math.max(...values);
  const line = values.map((v,i)=>[i*400/(values.length-1), max===min?80:145-(v-min)/(max-min)*132]);
  const d = 'M'+line.map(v=>v.join(' ')).join(' L');
  const el = $('chart');
  el.innerHTML = `<div id="chart-value"></div><svg tabindex="0" role="slider" aria-label="Historical close" aria-valuemin="1" aria-valuemax="${points.length}" class="${tone(values.at(-1)-values[0])}" viewBox="0 0 400 160">
    <defs><linearGradient id="chart-fill" x1="0" y1="0" x2="0" y2="1"><stop stop-color="currentColor" stop-opacity=".25"/><stop offset="1" stop-color="currentColor" stop-opacity="0"/></linearGradient></defs>
    ${[15,60,105,150].map(y=>`<path d="M0 ${y}h400" stroke="var(--line)" stroke-dasharray="4 4"/>`).join('')}
    <path d="${d} V160H0Z" fill="url(#chart-fill)"/>
    <path d="${d}" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round"/>
    <path id="cursor" stroke="var(--sub)" stroke-dasharray="4 3"/><circle id="marker" r="4" stroke="var(--panel)" stroke-width="2" fill="currentColor"/></svg>
    <div class="chart-label"><span>${shortDate(points[0][0])}</span><span>${shortDate(points.at(-1)[0])}</span></div>`;
  const svg = el.querySelector('svg');
  let index;
  function move(i) {
    index = Math.max(0, Math.min(i,points.length-1));
    const [x,y] = line[index];
    $('cursor').setAttribute('d',`M${x} 0v160`);
    $('marker').setAttribute('cx',x);
    $('marker').setAttribute('cy',y);
    $('chart-value').textContent = shortDate(points[index][0])+' · '+money(values[index]);
    svg.setAttribute('aria-valuenow',index+1);
    svg.setAttribute('aria-valuetext',$('chart-value').textContent);
  }
  move(points.length-1);
  svg.onpointermove = e => {
    const box = svg.getBoundingClientRect();
    move(Math.round((points.length-1)*(e.clientX-box.left)/box.width));
  };
  svg.onkeydown = e => {
    if (['ArrowLeft','ArrowRight'].includes(e.key)) { e.preventDefault(); move(index + (e.key==='ArrowLeft'?-1:1)); }
  };
}

function exportCsv() {
  if (!matched.length) return;
  const data = csvContent(matched,selectedColumns,date);
  const url = URL.createObjectURL(new Blob([data], {type:'text/csv;charset=utf-8'}));
  const link = document.createElement('a');
  link.download = `AMX-${morningView()?'morning-breaks':key}-${date}.csv`;
  link.href = url;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
  toast(`Exported ${matched.length} stocks`);
}
function updateFilters() {
  page = 1;
  toolbar();
  table();
  if (tab==='ipo') tabs();
}
function setStar(el) {
  const symbol = el.dataset.save;
  const remove = saved.has(symbol);
  if (remove) saved.delete(symbol); else saved.add(symbol);
  save('amx_watchlist',[...saved]);
  const focused = el === document.activeElement;
  const modalOpen = $('modal').open;
  if (key==='saved') render();
  else {
    header();
    for (const item of document.querySelectorAll('#body [data-save]')) {
      if (item.dataset.save===symbol) item.outerHTML=star(symbol);
    }
  }
  if (modalOpen) $('save-slot').innerHTML = star(symbol);
  if (focused) [...document.querySelectorAll(modalOpen?'#modal [data-save]':'#body [data-save]')].find(e=>e.dataset.save===symbol)?.focus();
  toast(symbol + (remove?' removed from':' added to') + ' watchlist');
}
function chime() {
  if (!sound || !audioCtx) return;
  const gain = audioCtx.createGain();
  gain.connect(audioCtx.destination);
  const time = audioCtx.currentTime;
  gain.gain.setValueAtTime(.06,time);
  gain.gain.exponentialRampToValueAtTime(.0001,time+.6);
  for (const [freq,delay] of [[660,0],[880,.12]]) {
    const osc = audioCtx.createOscillator();
    osc.frequency.value = freq;
    osc.connect(gain);
    osc.start(time+delay);
    osc.stop(time+.61);
  }
}
function toggleSound() {
  try {
    audioCtx ??= new AudioContext();
    audioCtx.resume();
    sound = !sound;
    chime();
    header();
    toast(sound?'Sound on for new live triggers':'Sound off');
  } catch { toast('Sound is unavailable in this browser.'); }
}
function changePage(by) {
  page+=by;
  $('results').scrollTop=0;
  table();
  $('panel').scrollIntoView({block:'start'});
}
const actions = {
  sound: toggleSound, feed: showFeed, settings: showSettings, filters: showFilters,
  columns: showColumns, csv: exportCsv, refresh: ()=>refresh(true),
  close: ()=>$('modal').close(), prev: ()=>changePage(-1), next: ()=>changePage(1),
  theme() {
    const root = document.documentElement;
    root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light';
    try { localStorage.setItem('nse_portal_theme',root.dataset.theme); } catch {}
    header();
  },
  reset() {
    filters={};
    $('modal').close();
    updateFilters();
  },
  defaults() {
    const cols = baseColumns[key].split(' ');
    for (const input of $('modal').querySelectorAll('input')) input.checked=cols.includes(input.name);
  },
  'apply-cols'() {
    const cols = [...$('modal').querySelectorAll('input:checked')].map(e=>e.name);
    if (cols.length<2) { toast('Choose at least one more column.'); return; }
    selectedColumns = cols;
    save('amx_columns_'+key,cols);
    if (key==='live') save('amx_breakout_columns',true);
    if (!cols.includes(sortKey)) { sortKey='symbol'; sortDir=1; }
    $('modal').close();
    table();
  },
};

document.addEventListener('click',e=>{
  const target = e.target.closest('button,[data-row]');
  if (!target) return;
  const d = target.dataset;
  if (d.do) return actions[d.do]();
  if (d.save) return setStar(target);
  if (d.open!=null || d.row!=null) return openStock(matched[d.open ?? d.row]);
  if (d.sort) {
    sortDir = d.sort===sortKey ? -sortDir : ['symbol','status','pause_age'].includes(d.sort)?1:-1;
    sortKey = d.sort;
    page = 1;
    table();
    document.querySelector(`[data-sort="${sortKey}"]`)?.focus({preventScroll:true});
  } else if (d.signal) {
    filters.signal = filters.signal===d.signal ? '' : d.signal;
    if (filters.signal) delete filters.direction;
    updateFilters();
  } else if (d.day) {
    bulkDay=d.day;
    resetView();
  } else if (d.segment!=null) {
    filters.segment=d.segment;
    updateFilters();
  } else if (d.clear) {
    delete filters[d.clear];
    updateFilters();
  } else if (d.range) {
    chartDays=+d.range;
    for (const b of document.querySelectorAll('[data-range]')) b.setAttribute('aria-pressed', b===target);
    drawChart();
  } else if (d.size || d.compact!=null) {
    if (d.size) { textSize=+d.size; save('nse_portal_font',textSize); }
    else { compact=Boolean(+d.compact); save('amx_compact',compact); }
    applyPrefs();
    for (const b of target.parentElement.children) b.setAttribute('aria-pressed', b===target);
  }
});
$('tools').addEventListener('change',e=>{
  if (!e.target.matches('select')) return;
  filters[e.target.name]=e.target.value;
  updateFilters();
});
$('tools').addEventListener('input',e=>{
  if (e.target.id!=='search') return;
  filters.q=e.target.value;
  page=1;
  table();
});
$('modal').addEventListener('submit',e=>{
  e.preventDefault();
  const form = e.target;
  if (+form.elements.min.value > +form.elements.max.value && form.elements.max.value) {
    form.elements.max.setCustomValidity('Max price must be at least the min price.');
    form.elements.max.reportValidity();
    return;
  }
  for (const el of form.elements) filters[el.name] = el.type==='checkbox' ? el.checked : el.value;
  $('modal').close();
  updateFilters();
});
$('modal').addEventListener('input',()=> $('filter-form')?.elements.max.setCustomValidity(''));
$('modal').addEventListener('click',e=>{
  if (e.target!==$('modal')) return;
  const box=$('modal').getBoundingClientRect();
  if (e.clientX<box.left || e.clientX>box.right || e.clientY<box.top || e.clientY>box.bottom) $('modal').close();
});
document.addEventListener('keydown',e=>{
  if (e.key==='/' && !e.ctrlKey && !e.metaKey && !$('modal').open && !e.target.matches('input,select')) {
    e.preventDefault();
    $('search')?.focus();
  }
});
window.addEventListener('hashchange',route);
$('nav').addEventListener('click',e=>{
  const a = e.target.closest('a');
  if (a?.hash===location.hash) resetView();
});

async function getJSON(path) {
  const response = await fetch(path,{cache:'no-store',signal:AbortSignal.timeout(10000)});
  if (!response.ok) throw new Error(path);
  if (response.headers.get('X-AMX-Live') === '1') useApi=true;
  return response.json();
}
async function getFeed() {
  if (useApi) {
    try {
      const live=await getJSON('/api/live');
      if (live.quotes) { useApi=true; return live; }
    } catch { /* A static host only has the JSON file. */ }
  }
  const snapshot = await getJSON('data/live_quotes.json?minute='+Math.floor(Date.now()/60000));
  // Pages may publish minutes after a cross. Keep the static fallback if Render is asleep.
  if (volumeTab() && location.hostname==='sinmohit01.github.io') {
    try {
      const response = await fetch('https://nse-rvol-live-screener.onrender.com/api/live',
        {cache:'no-store',signal:AbortSignal.timeout(3500)});
      if (response.ok) {
        const remote = await response.json();
        snapshot.volume_scan = volumeSession(istDay(),snapshot.volume_scan,remote.volume_scan);
      }
    } catch { /* The last published session remains visible. */ }
  }
  return snapshot;
}
async function loadFile(label,file,field,prior,query) {
  try {
    const data = await getJSON('data/'+file+'.json'+query);
    if (!data.trade_date || !Array.isArray(data[field])) throw new Error(file);
    errors.delete(label);
    return data;
  } catch { errors.add(label); return prior; }
}
function receive(data) {
  const before = feed;
  feed=recentQuotes(data);
  const active = isFresh(feed);
  const day = istDay();
  const prior = sessionTriggers(day, historyToday, read(triggerKey, null));
  const next = sessionTriggers(day, prior, data);
  const added = ['live_triggers','uc_live_triggers'].some(bucket =>
    next[bucket].some(hit=>hit.triggered_at && !prior[bucket].some(r=>r.symbol===hit.symbol)));
  const nextVolume = volumeSession(day, volumeToday, data.volume_scan);
  const volumeChanged = JSON.stringify(nextVolume) !== JSON.stringify(volumeToday);
  if (volumeChanged) {
    volumeToday = nextVolume;
    save(volumeKey, volumeToday);
  }
  const changed = JSON.stringify(next) !== JSON.stringify(historyToday);
  if (changed) {
    historyToday = next;
    save(triggerKey, next);
  }
  if (ready && active && added) chime();
  return changed || volumeChanged || before.updated_ist!==feed.updated_ist || before.quoted_count!==feed.quoted_count ||
    Boolean(document.querySelector('.feed.fresh'))!==active;
}
async function refresh(manual=false, announced=null) {
  if (busy) return;
  busy=true;
  if (ready) header();
  if (manual && useApi) {
    try {
      await getJSON('/api/refresh');
      await new Promise(resolve=>setTimeout(resolve,1200));
    } catch { /* Read the last available payload below. */ }
  }
  const query = announced ? '?scan='+parseIST(announced) : '';
  const results = await Promise.all([
    loadFile('Market data','market','stocks',market,query),
    loadFile('Strategy scans','latest','red_pause',scan,query),
    loadFile('IPO data','ipo_listed','ipos',ipo,query),
  ]);
  // A rolling deploy may serve files from different sessions. Keep the
  // current tables together until the announced revision is available.
  if (announced && (results[1].updated_ist !== announced ||
      results.some(item=>item.trade_date !== results[1].trade_date) ||
      ['Market data','Strategy scans','IPO data'].some(label=>errors.has(label)))) {
    busy=false;
    header();
    return;
  }
  [market,scan,ipo]=results;
  const quotes = await getFeed().catch(()=>null);
  if (quotes) { errors.delete('Quotes'); receive(quotes); }
  else { errors.add('Quotes'); receive(emptyFeed); }
  ready=true;
  busy=false;
  if (tab==='all' && !market.stocks && scan.red_pause) {
    history.replaceState(null,'','#red');
    route();
  } else render(Boolean(announced));
  if (manual) toast(errors.size?'Some data could not be refreshed':'Latest available data loaded');
}
async function poll() {
  if (busy || fetching || !ready || document.hidden) return;
  fetching=true;
  try {
    const data = await getFeed();
    if (busy) return;
    const wasFresh = !!document.querySelector('.feed.fresh');
    const changed = receive(data);
    const recovered = errors.delete('Quotes');
    if (Date.now() >= nextScanCheck && needsScanRefresh(data,scan,market,ipo)) {
      nextScanCheck = Date.now() + 30000;
      await refresh(false, data.scan_updated_ist);
      return;
    }
    if (changed || recovered) render(!wasFresh || isFresh(data));
  } catch {
    if (!busy && !isFresh(feed) && (!errors.has('Quotes') || historyToday.trigger_date !== istDay())) {
      errors.add('Quotes');
      receive(emptyFeed);
      render();
    }
  } finally { fetching=false; }
}
function schedule() {
  setTimeout(async()=>{ await poll(); schedule(); },useApi?5000:30000);
}
document.addEventListener('visibilitychange',()=>{ if (!document.hidden) poll(); });
applyPrefs();
route();
await refresh();
schedule();
