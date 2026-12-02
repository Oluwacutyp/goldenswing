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
        // Extend the line to the right edge (a trendline runs on).
        const w = scope.mediaSize.width;
        const slope = (y2 - y1) / (x2 - x1 || 1);
        const yEnd = y2 + slope * (w - x2);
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
function buildReaderChart(el: any, model: ReaderModel): any {
  const LWC = (window as any).LightweightCharts || LightweightCharts;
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
