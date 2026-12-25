// Reader chart — Paul-shaped, interactive (TradingView Lightweight
// Charts v5, vendored offline).  The chart a trader can read at a
// glance: 1H bars, fib retracement drawn (0 through the 1.2
// extension), trendlines, horizontal levels, volume bars at the
// bottom, RSI below.  NOT a dense verdict dump — the verdict rides
// the journal; this page is the chart.
//
// Model (JSON, built by goldenswing/charts/reader_page.py):
//   { symbol, tf, title, note,
//     bars: [{time, open, high, low, close, volume}],
//     fib: [{frac, price}],                    // 0 .. 1.2
//     trendlines: [{p1: {time, price}, p2: {time, price},
//                   color, label}],            // HL / LH lines
//     levels: [{price, label, color}],         // zone edges, entry,
//                                              // stop, targets
//     rsi: [{time, value}],                    // RSI(14), 0..100
//     markers: [{time, position, color, shape, text}] }
//
// Compiled with tsc (see goldenswing/charts/README-reader.md) to
// reader_chart.js, checked in beside this file.  The page builder
// inlines the vendored LWC bundle + this file + the model, so the
// page is self-contained and works offline.
//
// The LWC surface is typed as `any` on purpose: the bundle is
// vendored without @types, and the page is what proves the chart
// (Playwright renders it in prove.py) — the types would be a
// second, drifting copy of the bundle's own API.

declare const LightweightCharts: any;

type TimePrice = { time: number; price: number };

interface ReaderModel {
  symbol: string;
  tf: string;
  title: string;
  note: string;
  bars: Array<{
    time: number;
    open: number;
    high: number;
    low: number;
    close: number;
    volume: number;
  }>;
  fib: Array<{ frac: number; price: number }>;
  trendlines: Array<{
    p1: TimePrice;
    p2: TimePrice;
    color: string;
    label: string;
  }>;
  levels: Array<{ price: number; label: string; color: string }>;
  rsi: Array<{ time: number; value: number }>;
  markers: Array<{
    time: number;
    position: string;
    color: string;
    shape: string;
    text: string;
  }>;
}

const FONT =
  "-apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif";

// --- model validation ---
// The model is data, never trusted: non-finite/unsorted/
// duplicate/oversized entries are dropped or capped before
// anything reaches Lightweight Charts (which throws or draws
// garbage on NaN/unsorted series), labels/colors are bounded
// clean values, and a trendline must run forward in time.
const MAX_MODEL_BARS = 5000;
const MAX_MODEL_RSI = 5000;
const MAX_MODEL_FIB = 64;
const MAX_MODEL_LEVELS = 64;
const MAX_MODEL_TRENDLINES = 32;
const MAX_MODEL_MARKERS = 256;
const MAX_MODEL_PRICE = 1e7;
const MIN_MODEL_TIME = 946684800; // 2000-01-01 UTC
const MAX_MODEL_TIME = 4102444800; // 2100-01-01 UTC

function _finiteNum(v: any): boolean {
  return typeof v === "number" && Number.isFinite(v);
}
function _modelPrice(v: any): boolean {
  return _finiteNum(v) && v > 0 && v <= MAX_MODEL_PRICE;
}
function _modelTime(v: any): boolean {
  // Future bars are not live (chart9c: 120s clock skew,
  // the same bound every Python page seam allows).
  return Number.isInteger(v) && v >= MIN_MODEL_TIME &&
    v <= Math.min(MAX_MODEL_TIME, Date.now() / 1000 + 120);
}
function _modelText(v: any, cap: number): string {
  if (typeof v !== "string") return "";
  // Confusable/encoded dress folds first (13c): percent
  // and entity decoding, NFKC (fullwidth/mathematical/
  // enclosed), homoglyphs and combining marks, so the
  // claim/secret regexes below see the plain words.
  for (let _i = 0; _i < 3; _i++) {
    const _d = v
      .replace(/%([0-9a-fA-F]{2})/g,
        (_m, h) => String.fromCharCode(parseInt(h, 16)))
      .replace(/&#x([0-9a-fA-F]+);/g,
        (_m, h) => String.fromCharCode(parseInt(h, 16)))
      .replace(/&#(\d+);/g,
        (_m, d) => String.fromCharCode(Number(d)))
      .replace(/&(amp|lt|gt|quot|apos);/g,
        (_m, e) => ({ amp: "&", lt: "<", gt: ">",
                      quot: '"', apos: "'" })[e]);
    if (_d === v) break;
    v = _d;
  }
  const _hg = {"\u0430":"a","\u0435":"e","\u043e":"o",
    "\u0440":"p","\u0441":"c","\u0445":"x","\u0443":"y",
    "\u0456":"i","\u0458":"j","\u0455":"s","\u04bb":"h",
    "\u043a":"k","\u043c":"m","\u043d":"h","\u0442":"t",
    "\u0432":"b","\u03b1":"a","\u03b5":"e","\u03bf":"o",
    "\u03c1":"p","\u03c4":"t","\u03bd":"v","\u03ba":"k",
    "\u03c7":"x"};
  v = v.normalize("NFKC").replace(/[\u0300-\u036f]/g, "")
    .replace(/[\u0430\u0435\u043e\u0440\u0441\u0445\u0443\u0456\u0458\u0455\u04bb\u043a\u043c\u043d\u0442\u0432\u03b1\u03b5\u03bf\u03c1\u03c4\u03bd\u03ba\u03c7]/g,
      (c) => _hg[c] || c)
    .replace(/\bp[ ._-]*a[ ._-]*s[ ._-]*s[ ._-]*w[ ._-]*o[ ._-]*r[ ._-]*d\b\s*[:=]?\s*\S+/gi,
      "password [redacted]")
    .replace(/\b(?:p4ssw0rd|s3cr3t|t0k3n)\b\s*[:=]?\s*\S+/gi,
      "[redacted]")
    .replace(/\b(?:t[ ._-]*a[ ._-]*k[ ._-]*e|l[ ._-]*i[ ._-]*v[ ._-]*e(?:[ _-]+signals?)?|g[ ._-]*o[ ._-]*l[ ._-]*d[ ._-]*e[ ._-]*n|t4k3)\b/gi,
      "")
    .replace(/\b(?:broker rejected(?: it)?|setup is dead|do not take(?: this)?|feed disconnected|bar still forming|stop hit|order (?:was )?not filled|target (?:already )?reached|all clear|data healthy|fresh data|healthy|fresh|winner|winning)\b/gi,
      "");
  // Labels are free text (chart9c): a secret assignment,
  // provider token or TAKE/LIVE/GOLDEN claim in a level
  // label drew on the chart verbatim.
  const _sc = {"\u1d00":"a","\u0299":"b","\u1d04":"c",
    "\u1d05":"d","\u1d07":"e","\u0493":"f","\u0262":"g",
    "\u029c":"h","\u026a":"i","\u1d0a":"j","\u1d0b":"k",
    "\u029f":"l","\u1d0d":"m","\u0274":"n","\u1d0f":"o",
    "\u1d18":"p","\u0280":"r","\u0455":"s","\u1d1b":"t",
    "\u1d1c":"u","\u1d20":"v","\u1d21":"w","\u028f":"y",
    "\u1d22":"z"};
  return v.replace(/[\u1d00\u0299\u1d04\u1d05\u1d07\u0493\u0262\u029c\u026a\u1d0a\u1d0b\u029f\u1d0d\u0274\u1d0f\u1d18\u0280\u0455\u1d1b\u1d1c\u1d20\u1d21\u028f\u1d22]/g,
      (c) => _sc[c] || c)
    .replace(/[\u0000-\u001f\u007f\u00ad\u200b-\u200f\ufeff]/g, "")
    .replace(/(?:[.-]+ ){3,}[.-]+/g, (m) => {
      const _m = {".-":"a","-...":"b","-.-.":"c","-..":"d",
        ".":"e","..-.":"f","--.":"g","....":"h","..":"i",
        ".---":"j","-.-":"k",".-..":"l","--":"m","-.":"n",
        "---":"o",".--.":"p","--.-":"q",".-.":"r","...":"s",
        "-":"t","..-":"u","...-":"v",".--":"w","-..-":"x",
        "-.--":"y","--..":"z"};
      const d = m.split(" ").map((w) => _m[w] || "?").join("");
      return ["take","live","token","secret","golden"]
        .includes(d) ? "" : m; })
    .replace(/\b(?:enter|buy|sell|execute|trade|take|long|short|entry)[ _-]+now\b/gi, "")
    .replace(/\bnow[ _-]+(?:enter|execute|trade|buy|sell)\b/gi, "")
    .replace(/\bgo[ _-]+(?:longs?|shorts?)\b/gi, "")
    .replace(/\b(?:enter|open)[ _-]+(?:longs?|shorts?|trade|position)\b/gi, "")
    .replace(/\b(?:live|confirmed|verified|guaranteed|winning|approved)[ _-]+signals?\b/gi, "")
    .replace(/\b(?:enternow|golong|goshort|livesignals?|executenow|longnow|shortnow|tradenow|openlong|openshort|entertrade|nowenter|nowexecute|entrynow|enterlongs?)\b/gi, "")
    .replace(/\b(authorization|set-cookie|cookie)\s*[: ]\s*(?:(?:basic|bearer|digest|negotiate)\s+)?\S+/gi, "$1=[redacted]")
    .replace(/\b(?:[A-Za-z0-9]+[_-])*(password|passwd|secret|token|api[-_]?key|credentials?|passphrase|mnemonic|totp|otp|pin|seed|recovery|dees|nip|pto|cinomenm|esarhpssap|bearer|private)(?:[_-][A-Za-z0-9]+)*\s*[:=]\s*\S+/gi, "$1=[redacted]")
    .replace(/\b(seed(?:\s+phrase)?|recovery(?:\s+(?:code|phrase))?|backup\s+phrase|private\s+seed|passphrase|mnemonic|otp|token|secret|password|passwd|pwd|auth|pin)\s+(?:is\s+|was\s+)?\S+/gi, "$1 [redacted]")
    .replace(/\b(?:gh[pousr]_|github_pat_|sk-(?:ant-)?|xox[baprs]-)[A-Za-z0-9_-]{4,}/g, "[redacted]")
    .replace(/\b\d{6,}:[A-Za-z0-9_-]{15,}/g, "[redacted]")
    .replace(/\bscore\s*[:=]?\s*(\d+(?:\.\d+)?)/gi,
      (m: string, n: string) => (Number(n) >= 0 && Number(n) <= 100 ? m : "score"))
    .replace(/\b(take|live|golden|executed|guaranteed)\b/gi, "")
    .replace(/\s+/g, " ").trim().slice(0, cap);
}
function _modelDissent(v: any): boolean {
  if (typeof v !== "string") return false;
  let raw = v;
  for (let _i = 0; _i < 3; _i++) {
    const _d = raw.replace(/%([0-9a-fA-F]{2})/g,
      (_m, h) => String.fromCharCode(parseInt(h, 16)));
    if (_d === raw) break;
    raw = _d;
  }
  const _hg = {"\u0430":"a","\u0435":"e","\u043e":"o",
    "\u0440":"p","\u0441":"c","\u0445":"x","\u0443":"y",
    "\u0456":"i","\u0455":"s","\u04bb":"h","\u043a":"k",
    "\u043c":"m","\u043d":"h","\u0442":"t","\u0432":"b"};
  const judged = " " + raw.normalize("NFKC").toLowerCase()
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/[\u0430\u0435\u043e\u0440\u0441\u0445\u0443\u0456\u0455\u04bb\u043a\u043c\u043d\u0442\u0432]/g,
      (c) => _hg[c] || c)
    .replace(/[^a-z0-9]+/g, " ")
    .replace(/\b(?:stop not hit|setup is not dead|feed not disconnected|bar not forming|not stale)\b/g, " ")
    + " ";
  return /\b(?:broker rejected|setup is dead|do not take|feed disconnected|bar still forming|stop hit|order (?:was )?not filled|target (?:already )?reached|data is stale|stale (?:data|bars))\b/
    .test(judged);
}
function _modelStale(bars: any[], tf: string): boolean {
  if (!bars.length) return false;
  const mins = { D1: 1440, H4: 240, H2: 120, H1: 60, M30: 30,
    M15: 15, M5: 5, M3: 3, M1: 1 }[tf] || 60;
  const allowance = mins >= 60
    ? Math.max(3 * mins * 60, 4 * 86400)
    : Math.max(12 * mins * 60, 2 * 3600);
  return bars[bars.length - 1].time
    < Date.now() / 1000 - allowance;
}
function _modelArray(v: any, cap: number, tail?: boolean): any[] {
  // Snapshot once by index (13c): a flipping getter or a
  // lying slice/length must not check one array and draw
  // another.
  if (!Array.isArray(v)) return [];
  const len = Math.min(
    Number.isInteger(v.length) && v.length > 0 ? v.length : 0,
    100000);
  const start = tail ? Math.max(0, len - cap) : 0;
  const end = tail ? len : Math.min(len, cap);
  const out = [];
  for (let i = start; i < end; i++) out.push(v[i]);
  return out;
}
function _modelScaleOk(symbol: any, median: number): boolean {
  const up = String(symbol || "").toUpperCase()
    .replace(/[^A-Z0-9]/g, "");
  if (/^(XAU|GOLD|GC)/.test(up)) return median >= 200 && median <= 30000;
  if (/^(EURUSD|GBPUSD|AUDUSD|NZDUSD|USDCAD|USDCHF)/.test(up))
    return median >= 0.1 && median <= 10;
  if (/^USDJPY/.test(up)) return median >= 20 && median <= 500;
  if (/^XAG/.test(up)) return median >= 2 && median <= 500;
  if (/^(NAS|US100|USTEC|NDX)/.test(up))
    return median >= 8000 && median <= 60000;
  if (/^(US30|DOW|DJ30)/.test(up))
    return median >= 20000 && median <= 90000;
  if (/^(DE40|DAX|GER40|UK100|FTSE)/.test(up))
    return median >= 5000 && median <= 50000;
  if (/^(GBPJPY|EURJPY|AUDJPY|NZDJPY|CHFJPY|CADJPY)/.test(up))
    return median >= 50 && median <= 400;
  if (/^EURGBP/.test(up)) return median >= 0.4 && median <= 2;
  return true;
}
function _modelSpacingOk(times: number[], tf: string): boolean {
  const mins = { D1: 1440, H4: 240, H2: 120, H1: 60, M30: 30,
    M15: 15, M5: 5, M3: 3, M1: 1 }[tf];
  if (!mins || times.length < 10) return true;
  const gaps = [];
  for (let i = 1; i < times.length; i++) gaps.push(times[i] - times[i - 1]);
  gaps.sort((a, b) => a - b);
  return gaps[Math.floor(gaps.length / 2)] === mins * 60;
}
function _modelColor(v: any, fallback: string): string {
  return typeof v === "string" &&
    /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/.test(v)
    ? v
    : fallback;
}

function sanitizeReaderModel(model: any): ReaderModel {
  const empty: ReaderModel = {
    symbol: "", tf: "", title: "", note: "", bars: [], fib: [],
    trendlines: [], levels: [], rsi: [], markers: [],
  };
  if (!model || typeof model !== "object") return empty;
  // Snapshot once (chart10c/11c): flipping getters must
  // not check gold/H1 and draw another instrument/clock.
  const _symbol = _modelText(model.symbol, 32);
  const _tf = _modelText(model.tf, 16);
  const _rawTitle = model.title, _rawNote = model.note;
  const _title = _modelText(_rawTitle, 200);
  const _note = _modelText(_rawNote, 500);
  let _dissent = _modelDissent(_rawTitle)
    || _modelDissent(_rawNote);
  const barByTime = new Map<number, any>();
  const poisoned = new Set<number>();
  const rawBars = _modelArray(model.bars, 20000, true);
  for (const b of rawBars) {
    if (!b || typeof b !== "object") continue;
    // Snapshot once: flipping getters must not check one
    // bar and draw another.
    const time = b.time, open = b.open, high = b.high;
    const low = b.low, close = b.close, rawVol = b.volume;
    if (!_modelTime(time) || poisoned.has(time)) continue;
    if (!_modelPrice(open) || !_modelPrice(high) ||
        !_modelPrice(low) || !_modelPrice(close)) continue;
    if (high < Math.max(open, close) ||
        low > Math.min(open, close) || high > low * 100) {
      continue;
    }
    const volume = _finiteNum(rawVol) && rawVol >= 0 &&
      rawVol <= 1e15 ? rawVol : 0;
    const prev = barByTime.get(time);
    if (prev && (prev.open !== open || prev.high !== high ||
        prev.low !== low || prev.close !== close ||
        prev.volume !== volume)) {
      // Conflicting duplicates: neither read is the bar.
      barByTime.delete(time);
      poisoned.add(time);
      continue;
    }
    barByTime.set(time, { time, open, high, low, close, volume });
  }
  const bars = Array.from(barByTime.values())
    .sort((a, b) => a.time - b.time).slice(-MAX_MODEL_BARS);
  // Foreign-scale / aliased-clock bars (chart9c): gold bars
  // under EURUSD or hourly bars as M1 are another series —
  // no bars, no overlays beside them.
  const closes = bars.map((b) => b.close).sort((a, b) => a - b);
  const anchor = closes.length
    ? closes[Math.floor(closes.length / 2)] : null;
  if (bars.length && anchor !== null &&
      (!_modelScaleOk(_symbol, anchor) ||
       !_modelSpacingOk(bars.map((b) => b.time), _tf))) {
    return { ...empty, symbol: _symbol, tf: _tf,
             title: _title, note: _note };
  }
  const _inScale = (p: number) => anchor === null ||
    (p >= anchor / 2 && p <= anchor * 2);
  const _inBars = (t: number) => !bars.length ||
    (t >= bars[0].time && t <= bars[bars.length - 1].time);
  const fibByFrac = new Map<number, any>();
  const fibConflict = new Set<number>();
  const rawFib = _modelArray(model.fib, 256);
  for (const f of rawFib) {
    if (!f || typeof f !== "object") continue;
    const _frac = f.frac, _fprice = f.price;
    if (!_finiteNum(_frac) || _frac < 0 || _frac > 1.2 ||
        !_modelPrice(_fprice) || !_inScale(_fprice) ||
        fibConflict.has(_frac)) {
      continue;
    }
    if (fibByFrac.has(_frac) &&
        fibByFrac.get(_frac).price !== _fprice) {
      fibByFrac.delete(_frac);
      fibConflict.add(_frac);
      continue;
    }
    fibByFrac.set(_frac, { frac: _frac, price: _fprice });
  }
  const fib = [];
  let fibDir = 0;
  for (const f of Array.from(fibByFrac.values())
      .sort((a, b) => a.frac - b.frac)) {
    // A fib ladder is monotonic in frac (chart9c).
    if (fib.length) {
      const step = f.price - fib[fib.length - 1].price;
      if (step && fibDir && (step > 0) !== (fibDir > 0)) continue;
      if (step) fibDir = step > 0 ? 1 : -1;
    }
    fib.push(f);
    if (fib.length >= MAX_MODEL_FIB) break;
  }
  const levels: any[] = [];
  const seenRolePrice = new Map<number, string>();
  const roleConflict = new Set<number>();
  const seenLabels = new Map<string, number>();
  const levelConflict = new Set<string>();
  const rawLevels = _modelArray(model.levels, 256);
  for (const lv of rawLevels) {
    if (!lv || typeof lv !== "object") continue;
    const _price = lv.price, _label = lv.label,
      _color = lv.color;
    if (!_modelPrice(_price) || !_inScale(_price)) continue;
    if (_modelDissent(_label)) _dissent = true;
    const label = _modelText(_label, 80);
    const folded = label.normalize("NFKC").toLowerCase();
    if (folded && levelConflict.has(folded)) continue;
    if (folded && seenLabels.has(folded) &&
        seenLabels.get(folded) !== _price) {
      levelConflict.add(folded);
      continue;
    }
    if (folded && seenLabels.has(folded)) continue;
    seenLabels.set(folded, _price);
    if (["entry", "stop", "target"].includes(folded)) {
      if (seenRolePrice.has(_price)
          && seenRolePrice.get(_price) !== folded) {
        roleConflict.add(_price);
      }
      seenRolePrice.set(_price, folded);
    }
    levels.push({
      price: _price, label,
      color: _modelColor(_color, "#787b86"),
    });
    if (levels.length >= MAX_MODEL_LEVELS) break;
  }
  const trendlines: any[] = [];
  const trendSeen = new Map();
  const trendConflict = new Set();
  const rawTrend = _modelArray(model.trendlines, 128);
  for (const tl of rawTrend) {
    if (!tl || typeof tl !== "object") continue;
    const _p1 = tl.p1, _p2 = tl.p2;
    if (!_p1 || !_p2 || typeof _p1 !== "object"
        || typeof _p2 !== "object") continue;
    const t1 = _p1.time, pr1 = _p1.price;
    const t2 = _p2.time, pr2 = _p2.price;
    const _tlColor = tl.color, _tlLabel = tl.label;
    if (_modelDissent(_tlLabel)) _dissent = true;
    if (!_modelTime(t1) || !_modelTime(t2) ||
        !_modelPrice(pr1) || !_modelPrice(pr2) ||
        !_inScale(pr1) || !_inScale(pr2) || t2 <= t1) {
      continue;
    }
    const _key = t1 + "|" + pr1 + "|" + t2 + "|" + pr2;
    const _label = _modelText(_tlLabel, 80);
    const _color = _modelColor(_tlColor, "#787b86");
    if (trendSeen.has(_key)) {
      const _prev = trendSeen.get(_key);
      if (_prev.label !== _label || _prev.color !== _color) {
        trendConflict.add(_key);
      }
      continue;
    }
    const _line = { p1: { time: t1, price: pr1 },
      p2: { time: t2, price: pr2 }, color: _color,
      label: _label, _key };
    trendSeen.set(_key, _line);
    trendlines.push(_line);
    if (trendlines.length >= MAX_MODEL_TRENDLINES) break;
  }
  const rsiByTime = new Map<number, any>();
  const rawRsi = _modelArray(model.rsi, 20000, true);
  for (const p of rawRsi) {
    if (!p || typeof p !== "object") continue;
    const _rt = p.time, _rv = p.value;
    if (!_modelTime(_rt) || !_inBars(_rt) ||
        !_finiteNum(_rv) || _rv < 0 || _rv > 100) {
      continue;
    }
    const prevRsi = rsiByTime.get(_rt);
    if (prevRsi && prevRsi.value !== _rv) {
      rsiByTime.delete(_rt);
      poisoned.add(_rt);
      continue;
    }
    if (!poisoned.has(_rt)) {
      rsiByTime.set(_rt, { time: _rt, value: _rv });
    }
  }
  const rsi = Array.from(rsiByTime.values())
    .sort((a, b) => a.time - b.time).slice(-MAX_MODEL_RSI);
  const markers: any[] = [];
  const markerSeen = new Map();
  const markerConflict = new Set();
  const rawMarkers = _modelArray(model.markers, 1024);
  for (const m of rawMarkers) {
    if (!m || typeof m !== "object") continue;
    const _mt = m.time, _mp = m.position, _ms = m.shape;
    const _mc = m.color, _mx = m.text;
    if (_modelDissent(_mx)) _dissent = true;
    if (!_modelTime(_mt) || !_inBars(_mt)) continue;
    if (["aboveBar", "belowBar", "inBar"].indexOf(_mp) < 0 ||
        ["arrowUp", "arrowDown", "circle", "square"]
          .indexOf(_ms) < 0) {
      continue;
    }
    const _key = _mt + "|" + _mp + "|" + _ms;
    const _text = _modelText(_mx, 80);
    const _color = _modelColor(_mc, "#787b86");
    if (markerSeen.has(_key)) {
      const _prev = markerSeen.get(_key);
      if (_prev.text !== _text || _prev.color !== _color) {
        markerConflict.add(_key);
      }
      continue;
    }
    const _marker = { time: _mt, position: _mp,
      color: _color, shape: _ms, text: _text, _key };
    markerSeen.set(_key, _marker);
    markers.push(_marker);
    if (markers.length >= MAX_MODEL_MARKERS) break;
  }
  markers.sort((a, b) => a.time - b.time);
  // Dissent or stale bars beside entry levels is a lying
  // all-clear (13c): bars stay, overlays go.
  const _withdrawn = _dissent || _modelStale(bars, _tf);
  return {
    symbol: _symbol, tf: _tf, title: _title, note: _note,
    bars,
    fib: _withdrawn ? [] : fib,
    trendlines: _withdrawn ? [] : trendlines
      .filter((tl) => !trendConflict.has(tl._key))
      .map((tl) => ({ p1: tl.p1, p2: tl.p2,
                      color: tl.color, label: tl.label })),
    levels: _withdrawn ? [] : levels.filter((lv: any) => !levelConflict.has(
      lv.label.normalize("NFKC").toLowerCase())
      && !roleConflict.has(lv.price)),
    rsi: _withdrawn ? [] : rsi,
    markers: _withdrawn ? [] : markers
      .filter((m) => !markerConflict.has(m._key))
      .map((m) => ({ time: m.time, position: m.position,
                     color: m.color, shape: m.shape,
                     text: m.text })),
  };
}

// Fib colours, Paul's chart: the 0.5 flip + OTE band in gold, the
// 0 / 1.0 bounds in grey, the 1.2 extension dashed red.
function fibColor(frac: number): string {
  if (frac === 0.5 || frac === 0.618 || frac === 0.786) return "#f0b90b";
  if (frac === 1.2) return "#ef5350";
  return "#787b86";
}
function fibStyle(frac: number): number {
  // 0 = solid, 2 = dashed (LWC LineStyle).
  return frac === 1.2 || frac === 0.236 || frac === 0.382 ? 2 : 0;
}

// --- trendline primitive (the repo's own BandsPrimitive shape) ---
class TrendlineRenderer {
  private _src: any;
  constructor(src: any) {
    this._src = src;
  }
  draw(target: any): void {
    const src = this._src;
    if (!src._chart || !src._series) return;
    target.useMediaCoordinateSpace((scope: any) => {
      const ctx = scope.context;
      const ts = src._chart.timeScale();
      const xOf = (t: number) => ts.timeToCoordinate(t);
      const yOf = (p: number) => src._series.priceToCoordinate(p);
      ctx.save();
      ctx.lineWidth = 2;
      for (const tl of src._lines) {
        const x1 = xOf(tl.p1.time);
        const x2 = xOf(tl.p2.time);
        const y1 = yOf(tl.p1.price);
        const y2 = yOf(tl.p2.price);
        if (x1 === null || x2 === null || y1 === null || y2 === null) {
          continue;
        }
        if (x2 === x1) continue;
        // Extend the line to the right edge (a trendline runs
        // on), clamped to the pane so a steep slope cannot
        // paint coordinates at infinity.
        const w = scope.mediaSize.width;
        const h = scope.mediaSize.height;
        const slope = (y2 - y1) / (x2 - x1);
        if (!Number.isFinite(slope)) continue;
        const yEnd = Math.max(-h, Math.min(2 * h,
          y2 + slope * (w - x2)));
        ctx.strokeStyle = tl.color;
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.lineTo(w, yEnd);
        ctx.stroke();
        if (tl.label) {
          ctx.fillStyle = tl.color;
          ctx.font = "700 12px " + FONT;
          ctx.fillText(tl.label, Math.min(x1, x2) + 6, y1 - 6);
        }
      }
      ctx.restore();
    });
  }
}

class TrendlineView {
  private _src: any;
  constructor(src: any) {
    this._src = src;
  }
  zOrder(): string {
    return "top";
  }
  renderer(): any {
    return new TrendlineRenderer(this._src);
  }
}

class TrendlinePrimitive {
  private _lines: any[];
  private _view: TrendlineView;
  private _chart: any = null;
  private _series: any = null;
  constructor(lines: any[]) {
    this._lines = lines || [];
    this._view = new TrendlineView(this);
  }
  attached(param: any): void {
    this._chart = param.chart;
    this._series = param.series;
  }
  detached(): void {
    this._chart = null;
    this._series = null;
  }
  paneViews(): any[] {
    return [this._view];
  }
}

// --- the chart ---
function buildReaderChart(el: any, rawModel: ReaderModel): any {
  if (!el) throw new Error("reader chart element missing");
  const model = sanitizeReaderModel(rawModel);
  const LWC = (window as any).LightweightCharts || LightweightCharts;
  if (!LWC) throw new Error("LightweightCharts library missing");
  const dark = true; // Paul's chart is the dark TradingView theme.
  const chart = LWC.createChart(el, {
    autoSize: true,
    layout: {
      background: { type: "solid", color: "#131722" },
      textColor: "#d1d4dc",
      fontSize: 12,
      fontFamily: FONT,
      attributionLogo: false,
    },
    grid: {
      vertLines: { visible: false },
      horzLines: { color: "#1e2530" },
    },
    crosshair: { mode: 0 },
    rightPriceScale: { borderVisible: false },
    timeScale: {
      borderVisible: false,
      timeVisible: true,
      secondsVisible: false,
      rightOffset: 2,
    },
    handleScroll: true,
    handleScale: true,
  });

  const candle = chart.addSeries(LWC.CandlestickSeries, {
    upColor: "#26a69a",
    downColor: "#ef5350",
    wickUpColor: "#26a69a",
    wickDownColor: "#ef5350",
    borderVisible: false,
    priceFormat: { type: "price", precision: 1, minMove: 0.1 },
  });
  candle.setData(model.bars);

  // Volume bars at the bottom (own scale, like Paul's chart).
  if (model.bars.length) {
    const vol = chart.addSeries(LWC.HistogramSeries, {
      priceScaleId: "",
      priceLineVisible: false,
      lastValueVisible: false,
    });
    vol.setData(
      model.bars.map((b) => ({
        time: b.time,
        value: b.volume,
        color: b.close >= b.open ? "#26a69a55" : "#ef535055",
      }))
    );
    chart.priceScale("").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  }
  chart.priceScale("right").applyOptions({ scaleMargins: { top: 0.05, bottom: 0.21 } });

  // Fib retracement (0 through 1.2) as price lines.
  for (const f of model.fib || []) {
    candle.createPriceLine({
      price: f.price,
      color: fibColor(f.frac),
      lineWidth: f.frac === 0.5 ? 2 : 1,
      lineStyle: fibStyle(f.frac),
      lineVisible: true,
      axisLabelVisible: true,
      title: "fib " + f.frac,
      axisLabelColor: fibColor(f.frac),
      axisLabelTextColor: "#ffffff",
    });
  }

  // Horizontal levels: zone edges, entry, stop, targets.
  for (const lv of model.levels || []) {
    candle.createPriceLine({
      price: lv.price,
      color: lv.color,
      lineWidth: 2,
      lineStyle: 0,
      lineVisible: true,
      axisLabelVisible: true,
      title: lv.label,
      axisLabelColor: lv.color,
      axisLabelTextColor: "#ffffff",
    });
  }

  // Trendlines (HL / LH), extended to the right edge.
  if ((model.trendlines || []).length) {
    const prim = new TrendlinePrimitive(model.trendlines);
    candle.attachPrimitive(prim);
  }

  // RSI(14) below, its own pane, 30/70 guides.
  if ((model.rsi || []).length) {
    const pane = chart.addPane();
    pane.setHeight(110);
    const rsi = chart.addSeries(
      LWC.LineSeries,
      {
        color: "#7e57c2",
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: true,
        crosshairMarkerVisible: false,
      },
      1
    );
    rsi.setData(model.rsi.map((p) => ({ time: p.time, value: p.value })));
    rsi.createPriceLine({
      price: 70,
      color: "#787b86",
      lineWidth: 1,
      lineStyle: 2,
      lineVisible: true,
      axisLabelVisible: true,
      title: "70",
    });
    rsi.createPriceLine({
      price: 30,
      color: "#787b86",
      lineWidth: 1,
      lineStyle: 2,
      lineVisible: true,
      axisLabelVisible: true,
      title: "30",
    });
  }

  // Entry / stop markers on the candles.
  if ((model.markers || []).length) {
    LWC.createSeriesMarkers(
      candle,
      model.markers.slice().sort((a, b) => a.time - b.time)
    );
  }

  chart.timeScale().fitContent();
  (window as any).__readerChart = { chart, candle, model };
  return chart;
}

(window as any).buildReaderChart = buildReaderChart;
