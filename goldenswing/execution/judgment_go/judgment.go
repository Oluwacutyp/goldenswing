// The GoldenSwing judgment core, ported from
// goldenswing/execution/judgment.py + live/displacement.py
// (measure_reaction) + live/atr.py (canonical Wilder ATR).
//
// This is a transliteration, not a reimplementation: same
// inputs, same branches, same reason strings, same rounding —
// the Python rung is the reference and this rung must reproduce
// its verdicts exactly. Where Python semantics differ from
// Go's (round(), str(float), dict ordering), the pyjson.go
// helpers bridge them; where they agree (float64 arithmetic,
// NaN comparisons being false), the code shape is kept
// identical so the same edge cases fall out the same way.
//
// Boundary: the caller sends plain data only. The entry-clock
// frame arrives as bar arrays (full frame — the ATR reads the
// whole frame, the chart carries the last 12); pandas never
// crosses. Opaque evidence (chart_reads, tf_agreement,
// confluence, situation) rides through verbatim as RawMessage.
package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
)

// ------------------------------------------------------------ inputs

// CATEGORY_* — the funnel's reason categories
// (goldenswing/execution/funnel.py): ints, not strings.
const (
	catInvalidGeometry = 3
	catQuality         = 4
	catDirection       = 5
	catRegime          = 6
)

// Displacement thresholds (live/displacement.py).
const (
	dispMinATR     = 1.5
	dispWeakMinATR = 1.0
	dispMaxBars    = 3
	chartBarsN     = 12
)

// Bar is one entry-clock candle, full precision (the chart
// rounds to 2 decimals; the reaction reads the raw closes).
// T is the timestamp ISO string, or the position int when the
// frame index has no timestamp (RangeIndex in tests).
type Bar struct {
	T any      `json:"t"`
	O *float64 `json:"o"`
	H *float64 `json:"h"`
	L *float64 `json:"l"`
	C *float64 `json:"c"`
}

// Request is one judgment evaluation. Bars nil = no frame at
// all; Bars empty (non-nil) = an empty frame. ChartTF nil = no
// entry clock was selected. Structure, when present, is a
// pre-measured structure (Python's DecisionStructure.to_dict()
// shape) — the verdict is computed from it directly, skipping
// measurement; this is how the tie-break fixtures (which build
// structures by hand) run through the Go rung.
type Request struct {
	Candidate map[string]any  `json:"candidate"`
	Evidence  map[string]any  `json:"evidence"`
	Context   map[string]any  `json:"context"`
	Decision  map[string]any  `json:"decision"`
	Reader    map[string]any  `json:"reader"`
	EntryTF   *string         `json:"entry_tf"`
	ChartTF   *string         `json:"chart_tf"`
	Bars      []Bar           `json:"bars"`
	Structure json.RawMessage `json:"structure"`

	// The verbatim bytes of the reader and evidence objects,
	// set by run from a second decode — the decoded maps
	// above lose key order, and the echo must keep it (see
	// rawSub).
	readerRaw   json.RawMessage
	evidenceRaw json.RawMessage
}

// ------------------------------------------------------------ Python value helpers

// fnum converts a JSON value the way Python float() would for
// the values this path sees: numbers, numeric strings, bools.
// Nil / objects / unparseable strings fail (ok=false).
func fnum(v any) (float64, bool) {
	switch t := v.(type) {
	case nil:
		return 0, false
	case bool:
		if t {
			return 1, true
		}
		return 0, true
	case json.Number:
		f, err := t.Float64()
		return f, err == nil
	case float64:
		return t, true
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	case string:
		s := strings.TrimSpace(t)
		if s == "" {
			return 0, false
		}
		f, err := strconv.ParseFloat(s, 64)
		return f, err == nil
	default:
		return 0, false
	}
}

// optFloat mirrors judgment._f(value, default=None): None (or an
// unconvertible value) -> nil; otherwise the float.
func optFloat(v any) *float64 {
	f, ok := fnum(v)
	if !ok {
		return nil
	}
	return &f
}

// get returns m[k] or nil when m is nil / the key is absent.
func get(m map[string]any, k string) any {
	if m == nil {
		return nil
	}
	return m[k]
}

// getMap returns m[k] as a dict, or nil.
func getMap(m map[string]any, k string) map[string]any {
	v := get(m, k)
	if d, ok := v.(map[string]any); ok {
		return d
	}
	return nil
}

// pyInt mirrors int(v or 0) for direction-like fields: float
// truncates toward zero, numeric strings parse, nil -> 0.
func pyInt(v any) (int, error) {
	if v == nil {
		return 0, nil
	}
	if s, ok := v.(string); ok {
		s = strings.TrimSpace(s)
		if s == "" {
			return 0, errors.New("int() of empty string")
		}
		i, err := strconv.Atoi(s)
		if err != nil {
			// Python int("1.0") raises too; a float-valued
			// string is not an int here either.
			return 0, fmt.Errorf("invalid literal for int(): %q", s)
		}
		return i, nil
	}
	f, ok := fnum(v)
	if !ok {
		return 0, fmt.Errorf("int() of %T", v)
	}
	return int(f), nil // truncates toward zero, like int(float)
}

// canonLabel mirrors judgment._canon_label for the label
// spellings this path sees: fullwidth ASCII folds to ASCII,
// zero-width/format and combining marks drop, case folds,
// punctuation/spacing drops. A variant spelling is the
// same piece/TF — never a second vote (intel5c).
// confusableFold mirrors judgment._CONFUSABLES: Cyrillic/
// Greek/Armenian/small-cap glyphs that render as Latin
// letters are the same identity (intel6c homoglyph pieces).
var confusableFold = map[rune]rune{
	'\u0430': 'a', '\u0435': 'e', '\u043e': 'o', '\u0440': 'p',
	'\u0441': 'c', '\u0443': 'y', '\u0445': 'x', '\u043a': 'k',
	'\u043c': 'm', '\u043d': 'h', '\u0442': 't', '\u0432': 'b',
	'\u0456': 'i', '\u0458': 'j', '\u0455': 's', '\u0454': 'e',
	'\u044f': 'r', '\u0433': 'r', '\u0434': 'd', '\u0437': 'e',
	'\u0410': 'a', '\u0412': 'b', '\u0415': 'e', '\u041a': 'k',
	'\u041c': 'm', '\u041d': 'h', '\u041e': 'o', '\u0420': 'p',
	'\u0421': 'c', '\u0422': 't', '\u0425': 'x', '\u0406': 'i',
	'\u0408': 'j', '\u0405': 's', '\u0404': 'e', '\u042f': 'r',
	'\u03b1': 'a', '\u03bf': 'o', '\u03c1': 'p', '\u03c4': 't',
	'\u03c5': 'u', '\u03c7': 'x', '\u03ba': 'k', '\u03bd': 'v',
	'\u03b5': 'e', '\u03b9': 'i', '\u03bc': 'u', '\u03c9': 'w',
	'\u0391': 'a', '\u0392': 'b', '\u0395': 'e', '\u0397': 'h',
	'\u0399': 'i', '\u039a': 'k', '\u039c': 'm', '\u039d': 'n',
	'\u039f': 'o', '\u03a1': 'p', '\u03a4': 't', '\u03a7': 'x',
	'\u0396': 'z', '\u0585': 'o', '\u0578': 'n', '\u057d': 'u',
	'\u0251': 'a', '\u025b': 'e', '\u0261': 'g', '\u0269': 'i',
	'\u0280': 'r', '\u029f': 'l', '\u1d00': 'a', '\u1d04': 'c',
	'\u1d05': 'd', '\u1d07': 'e', '\u1d0a': 'j', '\u1d0b': 'k',
	'\u1d0d': 'm', '\u1d0f': 'o', '\u1d18': 'p', '\u1d1b': 't',
	'\u1d1c': 'u', '\u1d20': 'v', '\u1d21': 'w', '\u1d22': 'z',
	'\u028f': 'y', '\u029c': 'h', '\u0262': 'g', '\u0493': 'f',
	'\u0452': 'h', '\u0453': 'r', '\u04bb': 'h', '\u0451': 'e',
}

func canonLabel(s string) string {
	if len([]rune(s)) > 4096 {
		return ""
	}
	var b strings.Builder
	for _, r := range s {
		if folded, ok := confusableFold[r]; ok {
			r = folded
		}
		switch {
		case r >= 0xFF01 && r <= 0xFF5E:
			r -= 0xFEE0
		case r == 0x00A0:
			r = ' '
		case r == 0x00AD || r == 0x180E || r == 0xFEFF ||
			(r >= 0x200B && r <= 0x200F) ||
			(r >= 0x202A && r <= 0x202E) ||
			(r >= 0x2060 && r <= 0x2064) ||
			(r >= 0x0300 && r <= 0x036F) ||
			(r >= 0xFE00 && r <= 0xFE0F):
			continue
		}
		r = []rune(strings.ToLower(string(r)))[0]
		if (r >= 'a' && r <= 'z') || (r >= '0' && r <= '9') ||
			r == '_' {
			b.WriteRune(r)
		}
	}
	return b.String()
}

// exactNum mirrors judgment._exact_f: a real JSON number
// only (bool/string absent), finite.
func exactNum(v any) (float64, bool) {
	switch t := v.(type) {
	case json.Number:
		f, err := t.Float64()
		return f, err == nil && !math.IsNaN(f) &&
			!math.IsInf(f, 0)
	case float64:
		return t, !math.IsNaN(t) && !math.IsInf(t, 0)
	case int:
		return float64(t), true
	case int64:
		return float64(t), true
	}
	return 0, false
}

// exactDirection mirrors judgment._direction: exactly ±1.
func exactDirection(v any) int {
	f, ok := exactNum(v)
	if !ok {
		return 0
	}
	if f == 1 {
		return 1
	}
	if f == -1 {
		return -1
	}
	return 0
}

// rawSub returns the verbatim JSON bytes of one key of a raw
// object — the echo keeps the sender's key order. A decoded
// map re-encoded with json.Marshal sorts its keys, which
// rewrites the journal bytes for any dict whose keys are not
// already alphabetical (the proof: a confluence sent as
// direction/score/note came back direction/note/score). A
// JSON null reads as absent, like the Python “or {}“.
func rawSub(raw json.RawMessage, key string) json.RawMessage {
	if len(raw) == 0 {
		return nil
	}
	var m map[string]json.RawMessage
	if json.Unmarshal(raw, &m) != nil {
		return nil
	}
	v := m[key]
	if len(v) == 0 || string(v) == "null" {
		return nil
	}
	return v
}

// ------------------------------------------------------------ regime label

func parseRegimeLabel(label any) map[string]*string {
	out := map[string]*string{
		"direction": nil, "structure": nil, "volatility": nil,
		"phase": nil, "session": nil,
	}
	if label == nil {
		return out
	}
	s, ok := label.(string)
	if !ok || s == "" {
		return out
	}
	keys := []string{"direction", "structure", "volatility",
		"phase", "session"}
	parts := strings.Split(s, "/")
	for i, k := range keys {
		if i >= len(parts) {
			break
		}
		if parts[i] != "" {
			v := parts[i]
			out[k] = &v
		}
	}
	return out
}

func strVal(p *string) string {
	if p == nil {
		return ""
	}
	return *p
}

func structureClass(regime map[string]*string, inferred map[string]any) string {
	structure := strVal(regime["structure"])
	if structure == "" {
		if inferred != nil {
			if s, ok := inferred["regime"].(string); ok {
				structure = s
			}
		}
	}
	structure = strings.ToLower(structure)
	switch structure {
	case "clean_trend", "breakout", "trend":
		return "trend"
	case "range", "compression", "choppy", "reversal":
		return structure
	default:
		return "unknown"
	}
}

// ------------------------------------------------------------ the reaction measure

// atrPeriod is the canonical ATR period (live/atr.py ATR_N).
const atrPeriod = 14

// trueRange + Wilder ATR(14), mirroring the canonical ruler
// (live/atr.py atr_series, reached through
// reader/indicators.py atr): textbook seeding — the first
// value, at bar 13, is the mean of the first 14 true ranges,
// then Wilder's recursion. Fewer than 14 bars is unmeasured
// (the Python series is 0.0 there and _reaction_atr_last
// reads that as absent), never an EWM seeded from bar 0 —
// that was the pre-unification ruler (reader/indicators.py
// before 9a224e1) and this rung kept it after Python moved,
// which is the parity bug this shape fixes.
//
// The canonical recursion is a prepended pandas EWM:
// Series([seed, tr[14:]...]).ewm(alpha=1/14, adjust=False).
// pandas skips NaN and ±Inf observations, decaying the old
// weight by (1-alpha) per skipped bar, so the next finite
// value lands as (f*oldWt*acc + alpha*v)/(f*oldWt + alpha)
// with oldWt reset to 1 after it; a non-finite seed (a NaN
// or Inf true range inside the first 14) is skipped the
// same way and the first finite true range after it seeds
// the recursion. A nil bar field is exactly a NaN/Inf on
// the Python frame (the JSON boundary maps both to null),
// so nils feed the same skip path. The open never enters
// the true range. The first bar's prev_close is its own
// close (live/atr.py true_range).
func atrLast(bars []Bar) *float64 {
	// Mirrors live/atr.py exactly: a corrupt bar (non-finite
	// / non-positive / inverted, or a corrupt prev close)
	// has no true range; seeding waits for the first 14
	// finite true ranges; the Wilder recursion then skips
	// corrupt bars, the last honest ATR carrying.
	if len(bars) < atrPeriod {
		return nil
	}
	n := len(bars)
	tr := make([]float64, n)
	for i, b := range bars {
		pc := b.C
		if i > 0 {
			pc = bars[i-1].C
		}
		sound := b.H != nil && b.L != nil && b.C != nil &&
			pc != nil &&
			!math.IsNaN(*b.H) && !math.IsInf(*b.H, 0) &&
			!math.IsNaN(*b.L) && !math.IsInf(*b.L, 0) &&
			!math.IsNaN(*b.C) && !math.IsInf(*b.C, 0) &&
			!math.IsNaN(*pc) && !math.IsInf(*pc, 0) &&
			*b.H > 0 && *b.L > 0 && *b.C > 0 && *pc > 0 &&
			*b.H >= *b.L
		if !sound {
			tr[i] = math.NaN()
			continue
		}
		hl := *b.H - *b.L
		a := math.Abs(*b.H - *pc)
		c := math.Abs(*b.L - *pc)
		tr[i] = math.Max(hl, math.Max(a, c))
	}
	seed := 0.0
	seedIdx := -1
	finite := 0
	for i, v := range tr {
		if math.IsNaN(v) || math.IsInf(v, 0) {
			continue
		}
		finite++
		if finite <= atrPeriod {
			seed += v
			if finite == atrPeriod {
				seedIdx = i
			}
		}
	}
	if finite < atrPeriod {
		return nil
	}
	acc := seed / atrPeriod
	for _, v := range tr[seedIdx+1:] {
		if math.IsNaN(v) || math.IsInf(v, 0) {
			continue
		}
		acc = (acc*(atrPeriod-1) + v) / atrPeriod
	}
	if math.IsNaN(acc) || acc <= 0 {
		return nil
	}
	return &acc
}

// reaction is measure_reaction's output (live/displacement.py),
// transliterated: same comparisons in the same order, so NaN
// edges fall out the same way they do in Python (a NaN
// comparison is false in both languages).
type reaction struct {
	displacement          string
	displacementDirection int
	displacementATR       *float64
	acceptance            string
	acceptanceDirection   int
	acceptanceCloses      int
	followThrough         string
	followThroughDir      int
	retracementFrac       *float64
}

// barsSound mirrors displacement._bars_sound: every bar a
// possible candle (OHLC finite envelope prices, high >=
// max(open, close), low <= min(open, close)) and timestamp
// bars strictly increasing. One corrupt bar poisons the
// ATR and the leg — absent, never a measured displacement
// around the corruption (intel5c).
func barsSound(bars []Bar) bool {
	// OHLC soundness scopes to the leg window (last
	// dispMaxBars): an older corrupt bar only inflates or
	// skips in the ATR, understating displacement
	// fail-closed. Timestamp order is whole-frame.
	var prevT string
	for i, b := range bars {
		if s, ok := b.T.(string); ok {
			if i > 0 && prevT != "" && s <= prevT {
				return false
			}
			prevT = s
		}
		if i < len(bars)-dispMaxBars {
			continue
		}
		if b.O == nil || b.H == nil || b.L == nil ||
			b.C == nil {
			return false
		}
		for _, v := range []float64{*b.O, *b.H, *b.L, *b.C} {
			if math.IsNaN(v) || math.IsInf(v, 0) ||
				v < 1e-4 || v > 1e7 {
				return false
			}
		}
		if *b.H < *b.C || *b.L > *b.C || *b.H < *b.L {
			return false
		}
	}
	return len(bars) > 0
}

func measureReaction(bars []Bar, entry, stop float64, direction int) reaction {
	out := reaction{
		displacement: "none", displacementDirection: 0,
		acceptance: "rejected", acceptanceDirection: 0,
		acceptanceCloses: 0, followThrough: "failed",
		followThroughDir: 0,
	}
	priceOK := func(v float64) bool {
		return !math.IsNaN(v) && !math.IsInf(v, 0) &&
			v >= 1e-4 && v <= 1e7
	}
	if bars == nil || len(bars) < 2 ||
		(direction != 1 && direction != -1) ||
		!priceOK(entry) || !priceOK(stop) ||
		!barsSound(bars) {
		out.displacement = "absent"
		out.acceptance = "absent"
		out.followThrough = "absent"
		return out
	}
	atr := atrLast(bars)
	if atr == nil || math.IsNaN(*atr) || math.IsInf(*atr, 0) ||
		*atr > entry {
		out.displacement = "absent"
		out.acceptance = "absent"
		out.followThrough = "absent"
		return out
	}
	closes := make([]float64, len(bars))
	for i, b := range bars {
		if b.C == nil {
			closes[i] = math.NaN()
		} else {
			closes[i] = *b.C
		}
	}
	window := closes
	if len(window) > dispMaxBars {
		window = window[len(window)-dispMaxBars:]
	}
	upMove := (maxF(window) - entry) / *atr
	downMove := (entry - minF(window)) / *atr
	var moveATR float64
	var moveDir int
	var extreme float64
	if upMove >= downMove {
		moveATR, moveDir = upMove, 1
		extreme = maxF(window)
	} else {
		moveATR, moveDir = downMove, -1
		extreme = minF(window)
	}
	r3 := pyRound(moveATR, 3)
	out.displacementATR = &r3
	out.displacementDirection = moveDir
	if moveATR >= dispMinATR {
		out.displacement = "strong"
	} else if moveATR >= dispWeakMinATR {
		out.displacement = "weak"
	} else {
		out.displacement = "none"
		out.displacementDirection = 0
	}
	if out.displacement == "none" {
		out.acceptance = "absent"
		out.acceptanceDirection = 0
		out.acceptanceCloses = 0
	} else {
		lastTwo := closes[len(closes)-2:]
		beyond := 0
		if moveDir != 0 {
			for _, c := range lastTwo {
				if (c-entry)*float64(moveDir) > 0 {
					beyond++
				}
			}
		}
		out.acceptanceCloses = beyond
		out.acceptanceDirection = moveDir
		switch {
		case beyond == 2:
			out.acceptance = "accepted"
		case beyond == 1:
			out.acceptance = "forming"
		default:
			out.acceptance = "rejected"
		}
	}
	leg := math.Abs(extreme - entry)
	if leg > 0 {
		retraced := math.Abs(extreme-closes[len(closes)-1]) / leg
		r := pyRound(retraced, 3)
		out.retracementFrac = &r
		if r == 1.0 {
			out.followThrough = "returned"
			out.followThroughDir = 0
		} else if retraced <= 0.5 {
			out.followThrough = "held"
			out.followThroughDir = moveDir
		} else {
			out.followThrough = "failed"
			out.followThroughDir = moveDir
		}
	}
	return out
}

func maxF(xs []float64) float64 {
	m := xs[0]
	for _, x := range xs[1:] {
		// math.Max propagates NaN the way numpy's max does
		// for the all-finite frames this path sees; a NaN
		// close makes the move NaN, matching Python.
		if x > m || math.IsNaN(x) {
			m = x
		}
	}
	return m
}

func minF(xs []float64) float64 {
	m := xs[0]
	for _, x := range xs[1:] {
		if x < m || math.IsNaN(x) {
			m = x
		}
	}
	return m
}

// ------------------------------------------------------------ the measurement

type read struct {
	name      string
	direction int
	note      string
}

type chartBar struct {
	t any
	o float64
	h float64
	l float64
	c float64
}

type structure struct {
	displacement          string
	displacementDirection int
	displacementATR       *float64
	acceptance            string
	acceptanceDirection   int
	acceptanceCloses      int
	followThrough         string
	followThroughDir      int
	retracementFrac       *float64
	phase                 string
	biasD1                *int
	biasH4                *int
	asymmetryTotal        *float64
	asymmetryFloor        *float64
	asymmetryFlipped      bool
	roomR                 *float64
	session               *string
	adrPct                *float64
	situation             json.RawMessage // nil when absent
	marketContext         json.RawMessage // nil when absent
	census                json.RawMessage // the census contribution, always present
	anchor                json.RawMessage // nil when absent (hand-built)
	entryLevel            *float64
	stopLevel             *float64
	targetLevel           *float64
	chartReads            json.RawMessage
	tfAgreement           json.RawMessage
	confluence            json.RawMessage
	bars                  []chartBar
	chartTF               *string
	reads                 []read
}

func (s *structure) readsFor(direction int) []read {
	var out []read
	for _, r := range s.reads {
		if r.direction == direction {
			out = append(out, r)
		}
	}
	return out
}

// chartBars mirrors judgment._chart_bars: the last 12 bars,
// most recent last, rounded to 2 decimals; t is the ISO
// timestamp or the position within the tail. A frame that
// cannot be read as candles is no chart: nil bars -> [] (the
// Python top-of-function return), and a nil OHLC anywhere in
// the tail -> [] (the Python try/except path — float(None)
// raises, so the whole chart is absent, never partial).
func chartBars(bars []Bar) []chartBar {
	out := []chartBar{}
	if bars == nil {
		return out
	}
	tail := bars
	if len(tail) > chartBarsN {
		tail = tail[len(tail)-chartBarsN:]
	}
	for _, b := range tail {
		if b.O == nil || b.H == nil || b.L == nil || b.C == nil {
			return []chartBar{}
		}
	}
	for _, b := range tail {
		out = append(out, chartBar{
			t: b.T,
			o: pyRound(*b.O, 2),
			h: pyRound(*b.H, 2),
			l: pyRound(*b.L, 2),
			c: pyRound(*b.C, 2),
		})
	}
	return out
}

// ------------------------------------------------------------ census reads
//
// Census evidence -> judgment reads, by measurement — the Go port
// of goldenswing/execution/census_reads.py.  Same inputs, same
// reads, same contribution block, same reason strings: the Python
// rung is the reference and this rung must reproduce its verdicts
// exactly.  See census_reads.py for the measurement.
//
// No family currently earns a read: premium/discount and the
// named-candle taxonomy earned one in 6688404 but failed
// confirmation on the full inversion population in the
// 2026-12-12 re-measure (levels +0.35R/+0.44R n=99, inversions
// -0.06R/-0.05R n=752, reversed).  Every family is
// recorded-only with its measured reason.

// censusRecordedOnly is the recorded-only block: the families that
// earned no weight, with the measured reason.  Key order matches
// the Python RECORDED_ONLY_REASONS dict — the strict-mode JSON
// comparison is order-sensitive.
func censusRecordedOnly() oj {
	return oj{
		{"chart_patterns", "no weight earned — active patterns do not move expectancy (levels: active-for shift -0.34R, wrong direction)"},
		{"premium_discount", "no weight earned — failed confirmation on the full inversion population (levels +0.35R n=99, inversions -0.06R n=752, reversed; re-measured 2026-12-12)"},
		{"named_candlestick_taxonomy", "no weight earned — failed confirmation on the full inversion population (levels +0.44R n=99, inversions -0.05R n=752, reversed; re-measured 2026-12-12)"},
		{"breaker_blocks", "no weight earned — re-measured 2026-12-12 with the corrected definition (polarity was inverted): levels for -0.03R (wrong direction), against -0.04R (below the 0.10R bar); inversions against -0.21R"},
		{"mitigation_blocks", "no weight earned — failed confirmation (levels against -0.35R, inversions +0.11R, reversed; re-measured 2026-12-12)"},
		{"relative_strength", "not measurable — no DXY peer in the replay population"},
		{"internal_external_structure", "downside-filter evidence only — counter-internal pullback trap -0.104R both halves negative, fractal align 0/+4 chasing (breadth lane 2026-12-12); rides candidate context, never a vote"},
		{"engulfing", "no weight earned — too rare (levels: for n=3) and the against read moved the wrong way (+0.24R)"},
	}
}

// censusReads nets one census snapshot into judgment reads.
// No family currently earns a read, so reads is always empty
// and the contribution block names every family recorded-only.
// census is nil when the evidence carried no census at all.
func censusReads(census map[string]any) ([]read, oj) {
	recordedOnly := censusRecordedOnly()
	if census == nil || len(census) == 0 {
		return nil, oj{
			{"status", "absent"},
			{"voted", []any{}},
			{"recorded_only", recordedOnly},
		}
	}
	if status, _ := get(census, "status").(string); status != "recorded" {
		reason, _ := get(census, "reason").(string)
		// Secret-synonym dress (census11b): a passphrase/
		// token riding the reason never renders.
		lower := strings.ToLower(reason)
		for _, label := range []string{
			"passphrase", "pass phrase", "passcode",
			"authcode", "auth code", "seed phrase",
			"mnemonic", "private key", "access key",
			"secret key", "session cookie", "otp",
			"pin", "password", "secret", "token",
			"api_key", "api key", "apikey",
			"credential", "nekot"} {
			// Plain secret phrases (judge12c):
			// "passphrase is ..." renders no more
			// than "passphrase=..." on either rung.
			if strings.Contains(lower, label+"=") ||
				strings.Contains(lower, label+":") ||
				strings.Contains(lower, label+" is ") ||
				strings.Contains(lower, label+" was ") {
				reason = ""
				break
			}
		}
		if reason == "" {
			reason = "census unavailable"
		}
		return nil, oj{
			{"status", "not_recorded"},
			{"reason", reason},
			{"voted", []any{}},
			{"recorded_only", recordedOnly},
		}
	}
	// Extra vote/plural/synonym twin keys (census11b):
	// a second identity claiming the snapshot is not a
	// recorded census (census_reads.py allowlist).
	for key := range census {
		switch key {
		case "status", "frame", "bar_ts", "basis", "reason",
			"chart_patterns", "premium_discount",
			"breaker_blocks", "mitigation_blocks",
			"relative_strength", "candles":
		default:
			return nil, oj{
				{"status", "not_recorded"},
				{"reason", "census snapshot incomplete — family sections missing or unreadable"},
				{"voted", []any{}},
				{"recorded_only", recordedOnly},
			}
		}
	}
	// Foreign-scale premium/discount prices (census11b):
	// cents / x1000 / /1000 outside the gold envelope
	// 50..100000 is not a recorded read.
	if pd, ok := get(census, "premium_discount").(map[string]any); ok {
		if st, _ := get(pd, "status").(string); st == "recorded" {
			for _, key := range []string{
				"eq", "range_high", "range_low"} {
				if v, ok := get(pd, key).(float64); ok &&
					(v < 50.0 || v > 100000.0) {
					return nil, oj{
						{"status", "not_recorded"},
						{"reason", "census snapshot incomplete — family sections missing or unreadable"},
						{"voted", []any{}},
						{"recorded_only", recordedOnly},
					}
				}
			}
		}
	}
	// A bare {"status": "recorded"} is a forged census: a
	// recorded snapshot must carry every family section
	// (census_reads.py _CENSUS_SECTIONS, same check).
	for _, key := range []string{
		"chart_patterns", "premium_discount",
		"breaker_blocks", "mitigation_blocks",
		"relative_strength", "candles"} {
		sec, ok := get(census, key).(map[string]any)
		if !ok {
			return nil, oj{
				{"status", "not_recorded"},
				{"reason", "census snapshot incomplete — family sections missing or unreadable"},
				{"voted", []any{}},
				{"recorded_only", recordedOnly},
			}
		}
		if st, _ := get(sec, "status").(string); st != "recorded" && st != "unavailable" {
			return nil, oj{
				{"status", "not_recorded"},
				{"reason", "census snapshot incomplete — family sections missing or unreadable"},
				{"voted", []any{}},
				{"recorded_only", recordedOnly},
			}
		}
	}
	return nil, oj{
		{"status", "recorded"},
		{"voted", []any{}},
		{"recorded_only", recordedOnly},
	}
}

func measureDecisionStructure(req *Request) (*structure, error) {
	candidate := req.Candidate
	evidence := req.Evidence
	context := req.Context
	observed := getMap(evidence, "observed")
	inferred := getMap(evidence, "inferred")
	direction := exactDirection(get(candidate, "direction"))
	entry := optFloat(get(candidate, "entry"))
	stop := optFloat(get(candidate, "stop"))

	regime := parseRegimeLabel(get(context, "regime"))
	phase := structureClass(regime, inferred)
	situation := getMap(evidence, "situation")
	if phase == "unknown" {
		if intended := getMap(situation, "intended"); intended != nil {
			if sp, ok := intended["structure_phase"].(string); ok && sp != "" {
				phase = structureClass(map[string]*string{"structure": &sp}, nil)
			}
		}
	}

	var stopDist *float64
	if entry != nil && stop != nil {
		d := math.Abs(*entry - *stop)
		stopDist = &d
	} else {
		stopDist = optFloat(get(observed, "stop_dist"))
	}
	targets, _ := get(candidate, "targets").([]any)
	if len(targets) > 64 {
		targets = targets[:64]
	}
	var targetLevel *float64
	for _, raw := range targets {
		// First envelope target AHEAD of entry within one
		// entry distance (judgment.py); room_r is an R
		// multiple, never a price level.
		tv, ok := exactNum(raw)
		if ok && tv >= 1e-4 && tv <= 1e7 &&
			stopDist != nil && *stopDist != 0 &&
			entry != nil && direction != 0 &&
			(tv-*entry)*float64(direction) > 0 &&
			math.Abs(tv-*entry) <= *entry {
			t := tv
			targetLevel = &t
			break
		}
	}

	scoreTotal := optFloat(get(inferred, "score_total"))
	if scoreTotal == nil {
		scoreTotal = optFloat(get(candidate, "asymmetry_score"))
	}
	floor := optFloat(get(inferred, "floor"))
	if floor == nil {
		floorResult := getMap(req.Decision, "floor_result")
		floor = optFloat(get(floorResult, "floor"))
		if scoreTotal == nil {
			scoreTotal = optFloat(get(floorResult, "total"))
		}
	}
	// HTF bias: the snapshot's D1/H4 states first when measured
	// (audit P1 — the funnel's observed biases are absent for
	// the native routes, so they read null even when the
	// situation knows the bias); observed when the snapshot
	// has none; absent when neither has one.
	mc := getMap(evidence, "market_context")
	biasD1 := biasOf(get(observed, "bias_d1"))
	biasH4 := biasOf(get(observed, "bias_h4"))
	biasD1Source := "absent"
	if biasD1 != nil {
		biasD1Source = "observed"
	}
	biasH4Source := "absent"
	if biasH4 != nil {
		biasH4Source = "observed"
	}
	if mc != nil {
		if b := biasOf(get(mc, "bias_d1")); b != nil {
			biasD1 = b
			biasD1Source = "snapshot"
		}
		if b := biasOf(get(mc, "bias_h4")); b != nil {
			biasH4 = b
			biasH4Source = "snapshot"
		}
	}

	session := strOrNil(get(observed, "session_bucket"))
	if session == nil {
		session = strOrNil(get(context, "session"))
	}

	// The D1+H4 anchor (gs-core v0.3 port): from the snapshot's
	// D1/H4 biases + regime confidences, exactly the Python
	// compute_anchor reading. Recorded, never a vote.
	anchorOJ := computeAnchor(biasD1, biasH4,
		regimeConfOf(mc, "D1"), regimeConfOf(mc, "H4"),
		direction, boolOf(get(mc, "anchor_independent")))

	st := &structure{
		phase:            phase,
		biasD1:           biasD1,
		biasH4:           biasH4,
		anchor:           ojBytes(anchorOJ),
		asymmetryTotal:   scoreTotal,
		asymmetryFloor:   floor,
		asymmetryFlipped: boolOf(get(inferred, "score_flipped")),
		roomR:            optFloat(get(inferred, "room_r")),
		session:          session,
		adrPct:           optFloat(get(context, "adr_pct")),
		entryLevel:       entry,
		stopLevel:        stop,
		targetLevel:      targetLevel,
	}
	if situation != nil && len(situation) > 0 {
		st.situation = rawSub(req.evidenceRaw, "situation")
	}

	// Reaction reads from the entry-clock bars. chart_tf is
	// set only when the frame exists (the Python measurement
	// sets it inside `if entry_frame is not None`) — a
	// selected clock with no frame behind it is no chart.
	st.chartTF = req.ChartTF
	if req.Bars == nil {
		st.chartTF = nil
	}
	st.bars = chartBars(req.Bars)
	if entry != nil && stop != nil && stopDist != nil && *stopDist != 0 {
		r := measureReaction(req.Bars, *entry, *stop, direction)
		st.displacement = r.displacement
		st.displacementDirection = r.displacementDirection
		st.displacementATR = r.displacementATR
		st.acceptance = r.acceptance
		st.acceptanceDirection = r.acceptanceDirection
		st.acceptanceCloses = r.acceptanceCloses
		st.followThrough = r.followThrough
		st.followThroughDir = r.followThroughDir
		st.retracementFrac = r.retracementFrac
	} else {
		st.displacement = "absent"
		st.acceptance = "absent"
		st.followThrough = "absent"
	}

	// The reads.
	var reads []read
	if st.displacement == "weak" || st.displacement == "strong" {
		reads = append(reads, read{"displacement",
			st.displacementDirection,
			st.displacement + " " + pyStr(fOr(st.displacementATR, 0)) + " ATR"})
	}
	switch st.acceptance {
	case "accepted":
		reads = append(reads, read{"acceptance",
			st.acceptanceDirection,
			intStr(st.acceptanceCloses) + "/2 closes beyond the level"})
	case "forming":
		reads = append(reads, read{"acceptance",
			st.acceptanceDirection,
			intStr(st.acceptanceCloses) + "/2 closes beyond the level (acceptance forming)"})
	case "rejected":
		if st.displacementDirection != 0 {
			reads = append(reads, read{"acceptance",
				-st.displacementDirection,
				"closes rejected back inside the level"})
		}
	}
	switch st.followThrough {
	case "held":
		reads = append(reads, read{"follow_through",
			st.followThroughDir,
			"leg held (retraced " + pyStr(fOr(st.retracementFrac, 0)) + ")"})
	case "failed":
		if st.followThroughDir != 0 {
			reads = append(reads, read{"follow_through",
				-st.followThroughDir,
				"leg retraced " + pyStr(fOr(st.retracementFrac, 0))})
		}
	}
	if biasD1 != nil || biasH4 != nil {
		var votes []int
		if biasD1 != nil {
			votes = append(votes, *biasD1)
		}
		if biasH4 != nil {
			votes = append(votes, *biasH4)
		}
		allOne := true
		allNeg := true
		for _, v := range votes {
			if v != 1 {
				allOne = false
			}
			if v != -1 {
				allNeg = false
			}
		}
		if len(votes) > 0 && allOne {
			reads = append(reads, read{"htf_bias", 1, "D1+H4 with"})
		} else if len(votes) > 0 && allNeg {
			reads = append(reads, read{"htf_bias", -1, "D1+H4 against"})
		}
	}
	reader := req.Reader
	st.chartReads = rawSub(req.readerRaw, "chart_reads")
	// The TF agreement / confluence aggregates: the reader's
	// when the reader ran for this candidate (its chart-based
	// measurement at the level), else the snapshot's when a
	// snapshot exists (audit P1 — the native routes never get
	// a reader, so their agreement/confluence were always
	// empty), else absent.  Exactly ONE source feeds the
	// verdict per aggregate — never double-counted.  The raw
	// bytes ride the structure verbatim (the request carries
	// them), so the echo is byte-identical to the Python
	// rung's.
	mcRaw := rawSub(req.evidenceRaw, "market_context")
	readerTF := getMap(reader, "tf_agreement")
	readerCF := getMap(reader, "confluence")
	// A junk reader aggregate (no majority / no direction)
	// is not a measurement and must not mask the snapshot
	// (intel5c, mirroring judgment.py).
	if exactDirection(get(readerTF, "majority")) == 0 {
		readerTF = nil
	}
	if exactDirection(get(readerCF, "direction")) == 0 {
		readerCF = nil
	}
	tfAgSource := "absent"
	cfSource := "absent"
	if len(readerTF) > 0 {
		st.tfAgreement = rawSub(req.readerRaw, "tf_agreement")
		tfAgSource = "reader"
	} else if mc != nil {
		st.tfAgreement = rawSub(mcRaw, "tf_agreement")
		tfAgSource = "snapshot"
	}
	if len(readerCF) > 0 {
		st.confluence = rawSub(req.readerRaw, "confluence")
		cfSource = "reader"
	} else if mc != nil {
		st.confluence = rawSub(mcRaw, "confluence")
		cfSource = "snapshot"
	}
	tfAg := readerTF
	if len(tfAg) == 0 && mc != nil {
		tfAg = getMap(mc, "tf_agreement")
	}
	conf := readerCF
	if len(conf) == 0 && mc != nil {
		conf = getMap(mc, "confluence")
	}
	if maj := exactDirection(get(tfAg, "majority")); maj != 0 &&
		tfAgreementVotes(tfAg, maj, direction) {
		note := strOr(get(tfAg, "note"), "TF majority agrees")
		reads = append(reads, read{"tf_agreement", maj, note})
	}
	// A majority with the HTFs all absent does not vote (see
	// tfAgreementVotes): the agreement still rides the
	// structure for the journal, but no read joins `reads` —
	// the verdict cannot claim a structure direction from
	// lower TFs alone.
	if cd := confluenceVotes(conf, direction); cd != 0 {
		note := strOr(get(conf, "note"), "confluence votes")
		reads = append(reads, read{"confluence", cd, note})
	}
	// Census evidence: the wired census snapshot netted by
	// measurement (censusReads above — the port of
	// execution/census_reads.py).  No family currently earns
	// a read, so the contribution block rides the structure
	// as recorded-only and `reads` is unchanged.
	censusReads, censusBlock := censusReads(getMap(evidence, "census"))
	reads = append(reads, censusReads...)
	st.census = ojBytes(censusBlock)
	// The market-context record (audit P1): the snapshot
	// digest + which relationships were used / ignored /
	// irrelevant for THIS judgment, with the reason, + which
	// source fed each aggregate and bias.  The merged object
	// is built in the snapshot's own key order (the Python
	// builder's order — market_context.py _SNAPSHOT_KEYS,
	// then use / sources), so the echo is byte-identical to
	// the Python rung's.
	if mc != nil {
		aggregatesSource := "reader"
		if tfAgSource == "snapshot" || cfSource == "snapshot" {
			aggregatesSource = "snapshot"
		}
		st.marketContext = ojBytes(marketContextOJ(
			mcRaw, mc, direction, aggregatesSource,
			tfAgSource, cfSource, biasD1Source, biasH4Source))
	}
	st.reads = reads
	return st, nil
}

func tfAgreementVotes(tfAg map[string]any, majority, direction int) bool {
	// Mirrors judgment._tf_agreement_votes: at least one
	// structure TF on the majority side AND the stated
	// majority agrees with the agree/conflict counts.
	// Only known TF names count (canonical spellings),
	// duplicates once, a TF on both sides is no vote.
	if tfAg == nil || majority == 0 || direction == 0 {
		return false
	}
	allTFs := map[string]bool{
		"D1": true, "H4": true, "H2": true, "H1": true,
		"M30": true, "M15": true, "M5": true, "M3": true,
		"M1": true,
	}
	side := func(key string) (map[string]bool, bool) {
		raw, ok := tfAg[key].([]any)
		if !ok || len(raw) > 64 {
			return nil, false
		}
		out := map[string]bool{}
		for _, v := range raw {
			str, ok := v.(string)
			if !ok {
				return nil, false
			}
			tf := strings.ToUpper(canonLabel(str))
			if !allTFs[tf] {
				return nil, false
			}
			out[tf] = true
		}
		return out, true
	}
	agree, okA := side("agree")
	conflict, okC := side("conflict")
	if !okA || !okC {
		return false
	}
	for tf := range agree {
		if conflict[tf] {
			return false
		}
	}
	var majoritySide map[string]bool
	if majority == direction {
		if len(agree) <= len(conflict) {
			return false
		}
		majoritySide = agree
	} else {
		if len(conflict) <= len(agree) {
			return false
		}
		majoritySide = conflict
	}
	for _, tf := range []string{"D1", "H4", "H1"} {
		if majoritySide[tf] {
			return true
		}
	}
	return false
}

// confluenceVotes mirrors judgment._confluence_votes:
// score is a piece count equal to the unique canonical
// pieces when stated; an against vote needs >= 2 unique
// against pieces outnumbering the for score.
func confluenceVotes(conf map[string]any, direction int) int {
	confDir := exactDirection(get(conf, "direction"))
	if confDir == 0 {
		return 0
	}
	score, scoreOK := exactNum(get(conf, "score"))
	hasScore := get(conf, "score") != nil
	if hasScore && (!scoreOK || score != math.Trunc(score) ||
		score < 0 || score > 100) {
		return 0
	}
	piecesOf := func(key string) (map[string]bool, bool) {
		raw, present := conf[key]
		if !present || raw == nil {
			return map[string]bool{}, true
		}
		list, ok := raw.([]any)
		if !ok || len(list) > 256 {
			return nil, false
		}
		out := map[string]bool{}
		for _, v := range list {
			str, ok := v.(string)
			if !ok {
				return nil, false
			}
			// Leet digit spellings are the same piece
			// ("0b" = "ob"), mirroring judgment._LEET.
			piece := strings.NewReplacer(
				"0", "o", "1", "l", "3", "e", "4", "a",
				"5", "s", "7", "t", "8", "b", "2", "z",
			).Replace(canonLabel(str))
			if piece == "" {
				return nil, false
			}
			out[piece] = true
		}
		return out, true
	}
	pieces, okP := piecesOf("pieces")
	against, okA := piecesOf("against")
	if !okP || !okA {
		return 0
	}
	for piece := range pieces {
		if against[piece] {
			// A piece on BOTH sides is a contradictory
			// aggregate, never a vote through its own
			// opposition (judgment.py judge5a; the Go
			// mirror lacked the check — intel6c).
			return 0
		}
	}
	if len(pieces) > 0 {
		if hasScore && int(score) != len(pieces) {
			return 0
		}
		if !hasScore {
			score, hasScore = float64(len(pieces)), true
		}
	}
	againstN := len(against)
	if direction != 0 && confDir == -direction {
		if againstN < 2 {
			return 0
		}
		if hasScore && float64(againstN) <= score {
			return 0
		}
		return confDir
	}
	if !hasScore || score < 2 {
		return 0
	}
	if againstN > 0 && score <= float64(againstN) {
		return 0
	}
	return confDir
}

func biasOf(v any) *int {
	f, ok := fnum(v)
	if !ok {
		return nil
	}
	if f == 1 || f == -1 {
		i := int(f)
		return &i
	}
	return nil
}

// computeAnchor mirrors market_context.compute_anchor exactly:
// same fields, same strings, strength rounded to 4 decimals. The
// D1+H4 anchor (gs-core v0.3 port): side = sign agreement of the
// discrete biases (both ±1 and equal — exactly the Rust rule with
// |bias| = 1 > 0.15); strength = mean D1/H4 regime_confidence when
// measured, else nil (never invented). NEVER a vote — the htf_bias
// read already votes the agreement once. Key order is the Python
// dict's (side, strength, d1_bias, h4_bias, action, reason).
func computeAnchor(biasD1, biasH4 *int, confD1, confH4 *float64,
	direction int, independent bool) oj {
	var d1, h4 *int
	if biasD1 != nil && (*biasD1 == 1 || *biasD1 == -1) {
		d1 = biasD1
	}
	if biasH4 != nil && (*biasH4 == 1 || *biasH4 == -1) {
		h4 = biasH4
	}
	side := 0
	if d1 != nil && h4 != nil && *d1 == *h4 {
		side = *d1
	}
	var strength *float64
	var confs []float64
	for _, c := range []*float64{confD1, confH4} {
		if c != nil && !math.IsNaN(*c) && !math.IsInf(*c, 0) {
			confs = append(confs, *c)
		}
	}
	if side != 0 && len(confs) > 0 {
		sum := 0.0
		for _, c := range confs {
			sum += c
		}
		s := pyRound(sum/float64(len(confs)), 4)
		strength = &s
	}
	var action string
	switch {
	case independent:
		action = "independent"
	case direction != 1 && direction != -1:
		action = "no_direction"
	case side == 0:
		action = "no_anchor"
	case side == direction:
		action = "with"
	default:
		action = "against"
	}
	biasText := func(b *int) string {
		if b == nil {
			return "absent"
		}
		return fmt.Sprintf("%+d", *b)
	}
	var base string
	if side != 0 {
		strengthText := "unmeasured"
		if strength != nil {
			strengthText = strconv.FormatFloat(*strength, 'f', 2, 64)
		}
		base = fmt.Sprintf("D1+H4 anchor %+d (strength %s): D1 bias %+d, H4 bias %+d",
			side, strengthText, *d1, *h4)
	} else {
		base = "no D1+H4 anchor: D1 bias " + biasText(d1) +
			", H4 bias " + biasText(h4) +
			" — the higher timeframes do not agree"
	}
	sideWord := "LONG"
	if direction == -1 {
		sideWord = "SHORT"
	}
	tail := ""
	switch action {
	case "with":
		tail = " — candidate " + sideWord + " with the anchor"
	case "against":
		tail = " — candidate " + sideWord + " against the anchor"
	case "independent":
		tail = " — anchor-independent playbook: the anchor does not govern this route"
	case "no_direction":
		tail = " — no candidate direction"
	}
	return oj{
		{"side", side},
		{"strength", fOrNil(strength)},
		{"d1_bias", intOrNil(d1)},
		{"h4_bias", intOrNil(h4)},
		{"action", action},
		{"reason", base + tail},
	}
}

// regimeConfOf reads one TF's regime_confidence from the snapshot
// map (nil when the snapshot or the digest has none).
func regimeConfOf(mc map[string]any, tf string) *float64 {
	if mc == nil {
		return nil
	}
	return optFloat(get(getMap(getMap(mc, "per_tf"), tf),
		"regime_confidence"))
}

// regimeConfFromRaw reads one TF's regime_confidence from the
// merged market_context raw bytes (the decode path).
func regimeConfFromRaw(mcRaw json.RawMessage, tf string) *float64 {
	perTF := rawSub(mcRaw, "per_tf")
	if perTF == nil {
		return nil
	}
	var m map[string]map[string]any
	if json.Unmarshal(perTF, &m) != nil {
		return nil
	}
	d, ok := m[tf]
	if !ok {
		return nil
	}
	return optFloat(d["regime_confidence"])
}

// anchorIndependentFromRaw reads the snapshot's anchor_independent
// flag from the merged market_context raw bytes (false when absent).
func anchorIndependentFromRaw(mcRaw json.RawMessage) bool {
	var m map[string]any
	if json.Unmarshal(mcRaw, &m) != nil {
		return false
	}
	return boolOf(m["anchor_independent"])
}

// deriveAnchor computes the anchor for a structure that carries
// none (a hand-built structure, fed to the verdict directly):
// from the structure's own biases + the snapshot it carries, the
// same reading the measurement computes. It feeds the verdict's
// market_state only — the structure's own anchor stays nil, exactly
// like the Python verdict_from_structure fallback.
func deriveAnchor(st *structure, direction int) oj {
	var confD1, confH4 *float64
	var independent bool
	if st.marketContext != nil {
		confD1 = regimeConfFromRaw(st.marketContext, "D1")
		confH4 = regimeConfFromRaw(st.marketContext, "H4")
		independent = anchorIndependentFromRaw(st.marketContext)
	}
	return computeAnchor(st.biasD1, st.biasH4, confD1, confH4,
		direction, independent)
}

// anchorActionSide reads the action + side out of an anchor's raw
// bytes ("" / 0 when absent or unreadable).
func anchorActionSide(raw json.RawMessage) (string, int) {
	if len(raw) == 0 {
		return "", 0
	}
	var m map[string]any
	if json.Unmarshal(raw, &m) != nil {
		return "", 0
	}
	action, _ := m["action"].(string)
	side, _ := pyInt(m["side"])
	return action, side
}

func boolOf(v any) bool {
	b, ok := v.(bool)
	return ok && b
}

func strOrNil(v any) *string {
	s, ok := v.(string)
	if !ok || s == "" {
		// Python: observed.get("session_bucket") or
		// context.get("session") — an empty string is falsy
		// and falls through; a non-string is kept as-is by
		// `or`, but the record only ever carries strings.
		// Non-string values are not a session.
		return nil
	}
	return &s
}

func fOr(p *float64, def float64) float64 {
	if p == nil {
		return def
	}
	return *p
}

// strOr mirrors str(v or def): a truthy value rendered the way
// Python str() renders it (strings as-is, numbers via repr,
// bools as True/False); a falsy value falls to the default.
func strOr(v any, def string) string {
	if !truthy(v) {
		return def
	}
	switch t := v.(type) {
	case string:
		return t
	case bool:
		if t {
			return "True"
		}
		return "False"
	case json.Number:
		if f, err := t.Float64(); err == nil {
			return pyStr(f)
		}
		return t.String()
	case float64:
		return pyStr(t)
	case int:
		return strconv.Itoa(t)
	case int64:
		return strconv.FormatInt(t, 10)
	default:
		return def
	}
}

// truthy mirrors Python truthiness for the values this path
// sees: nil/"" / 0 / false / empty list or dict are falsy.
func truthy(v any) bool {
	switch t := v.(type) {
	case nil:
		return false
	case bool:
		return t
	case string:
		return t != ""
	case json.Number:
		f, err := t.Float64()
		return err == nil && f != 0
	case float64:
		return t != 0
	case int:
		return t != 0
	case int64:
		return t != 0
	case []any:
		return len(t) > 0
	case map[string]any:
		return len(t) > 0
	default:
		return true
	}
}

func intStr(i int) string { return strconv.Itoa(i) }

// ------------------------------------------------------------ market context (audit P1)
//
// The Go port of execution/market_context.py's classification:
// per-relationship used / ignored / irrelevant for one
// judgment, with the reason and the bearing.  The strings are
// IDENTICAL to the Python module's — strict mode compares the
// verdicts byte-for-byte, so a wording drift here is a port
// bug, not a style difference.

const confidenceUncalibratedCap = 0.75

func pyListRepr(items []string) string {
	// Python repr of a sorted list of strings:
	// ['H4', 'M15', 'M5'].
	out := "["
	for i, s := range items {
		if i > 0 {
			out += ", "
		}
		out += "'" + s + "'"
	}
	return out + "]"
}

func roleTFs(roleMap map[string]any) map[string]bool {
	out := map[string]bool{}
	if roleMap == nil {
		return out
	}
	for _, key := range []string{"context_tf", "formation_tf",
		"refinement_tf", "trigger_tf", "entry_tf",
		"management_tf", "invalidation_tf"} {
		v, _ := get(roleMap, key).(string)
		if v == "" {
			continue
		}
		for _, tf := range strings.Split(v, ",") {
			tf = strings.TrimSpace(tf)
			if tf != "" {
				out[tf] = true
			}
		}
	}
	return out
}

func relationshipBearing(rel map[string]any) (any, bool) {
	// The direction a relationship's evidence supports (+1 /
	// -1), 0 when contested, nil (ok=false) when the kind has
	// no directional bearing at all.
	kind, _ := get(rel, "kind").(string)
	ev := getMap(rel, "evidence")
	switch kind {
	case "aligned":
		bh, errH := pyInt(get(ev, "bias_h"))
		bl, errL := pyInt(get(ev, "bias_l"))
		if errH == nil && errL == nil && bh == bl &&
			(bh == 1 || bh == -1) {
			return bh, true
		}
		return nil, false
	case "correcting":
		bh, err := pyInt(get(ev, "bias_h"))
		if err == nil && (bh == 1 || bh == -1) {
			return bh, true
		}
		return nil, false
	case "conflicting", "reversal_attempt":
		return 0, true
	}
	return nil, false
}

func classifyContextUse(mc map[string]any, direction int,
	aggregatesSource string) []any {
	rels, _ := get(mc, "relationships").([]any)
	roleMap := getMap(mc, "role_map")
	tfs := roleTFs(roleMap)
	out := []any{}
	for _, rv := range rels {
		rel, _ := rv.(map[string]any)
		if rel == nil {
			continue
		}
		htf, _ := get(rel, "htf").(string)
		ltf, _ := get(rel, "ltf").(string)
		source, _ := get(rel, "source").(string)
		if source == "" {
			source = "engine"
		}
		kindRaw := get(rel, "kind")
		kind, _ := kindRaw.(string)
		kindVal := any(nil)
		if kindRaw != nil {
			kindVal = kind
		}
		reason := ""
		relReason, _ := get(rel, "reason").(string)
		base := oj{
			{"htf", htf},
			{"ltf", ltf},
			{"source", source},
			{"kind", kindVal},
		}
		status := ""
		var bearing any
		switch {
		case aggregatesSource == "reader":
			status = "ignored"
			reason = "the reader's chart-based agreement/confluence supplied the verdict's aggregates for this candidate; the snapshot's relationships are recorded but did not feed the verdict"
		case roleMap == nil:
			status = "ignored"
			reason = "no role map for this evaluation — the snapshot's relationships could not be classified for a playbook"
		case !tfs[htf] && !tfs[ltf]:
			status = "irrelevant"
			sorted := make([]string, 0, len(tfs))
			for tf := range tfs {
				sorted = append(sorted, tf)
			}
			sort.Strings(sorted)
			reason = "neither " + htf + " nor " + ltf +
				" is a role timeframe for this playbook (roles: " +
				pyListRepr(sorted) + ")"
		case kindRaw == nil:
			status = "ignored"
			if relReason == "" {
				relReason = "bias unmeasured"
			}
			reason = "insufficient state — " + relReason
		case kind != "aligned" && kind != "correcting" &&
			kind != "conflicting" && kind != "reversal_attempt":
			status = "ignored"
			reason = "no directional bearing (" + kind + " — " +
				relReason + ")"
		default:
			b, ok := relationshipBearing(rel)
			if !ok {
				status = "ignored"
				reason = kind + " but the bearing could not be measured (bias unmeasured)"
			} else {
				status = "used"
				bearing = b
				if kind == "conflicting" || kind == "reversal_attempt" {
					reason = kind + ": " + relReason + " — contested, named in the record, not a vote (disagreement is evidence, never a veto)"
				} else if direction == 1 || direction == -1 {
					side := "against"
					if b == direction {
						side = "with"
					}
					reason = kind + ": " + relReason + " — bears " + side + " the candidate direction"
				} else {
					reason = kind + ": " + relReason + " — bears no bearing on (no candidate direction) the candidate direction"
				}
			}
		}
		rec := append(oj{}, base...)
		rec = append(rec,
			ojPair{"status", status},
			ojPair{"bearing", bearing},
			ojPair{"reason", reason},
		)
		out = append(out, rec)
	}
	return out
}

// marketContextOJ builds the structure's market_context block:
// the snapshot's own fields (verbatim, in the Python builder's
// key order) + the usage record + the sources.
func marketContextOJ(mcRaw json.RawMessage, mc map[string]any,
	direction int, aggregatesSource, tfAgSource, cfSource,
	biasD1Source, biasH4Source string) oj {
	return oj{
		{"version", rawSub(mcRaw, "version")},
		{"situation_id", rawSub(mcRaw, "situation_id")},
		{"created_at", rawSub(mcRaw, "created_at")},
		{"as_of", rawSub(mcRaw, "as_of")},
		{"max_bar_ts", rawSub(mcRaw, "max_bar_ts")},
		{"per_tf", rawSub(mcRaw, "per_tf")},
		{"relationships", rawSub(mcRaw, "relationships")},
		{"bias_d1", rawSub(mcRaw, "bias_d1")},
		{"bias_h4", rawSub(mcRaw, "bias_h4")},
		{"tf_agreement", rawSub(mcRaw, "tf_agreement")},
		{"confluence", rawSub(mcRaw, "confluence")},
		{"role_map", rawSub(mcRaw, "role_map")},
		{"playbook", rawSub(mcRaw, "playbook")},
		{"excluded_tfs", rawSub(mcRaw, "excluded_tfs")},
		{"anchor_independent", rawSub(mcRaw, "anchor_independent")},
		{"use", classifyContextUse(mc, direction, aggregatesSource)},
		{"tf_agreement_source", tfAgSource},
		{"confluence_source", cfSource},
		{"bias_d1_source", biasD1Source},
		{"bias_h4_source", biasH4Source},
	}
}

// marketContextSummary is the verdict's compact top-level read
// of the market context: which relationships were used /
// ignored / irrelevant, and which source fed each aggregate and
// bias.  Built from the merged market_context raw bytes, in the
// Python verdict's key order.
func marketContextSummary(mcRaw json.RawMessage) oj {
	dec := json.NewDecoder(bytes.NewReader(mcRaw))
	dec.UseNumber()
	var mc map[string]any
	if err := dec.Decode(&mc); err != nil || mc == nil {
		return oj{}
	}
	var used, ignored, irrelevant []any
	if useList, ok := get(mc, "use").([]any); ok {
		for _, uv := range useList {
			um, _ := uv.(map[string]any)
			if um == nil {
				continue
			}
			name, _ := get(um, "htf").(string)
			name += "->"
			ltf, _ := get(um, "ltf").(string)
			name += ltf
			switch get(um, "status") {
			case "used":
				used = append(used, name)
			case "ignored":
				ignored = append(ignored, name)
			case "irrelevant":
				irrelevant = append(irrelevant, name)
			}
		}
	}
	if used == nil {
		used = []any{}
	}
	if ignored == nil {
		ignored = []any{}
	}
	if irrelevant == nil {
		irrelevant = []any{}
	}
	strVal := func(key string) any {
		v := get(mc, key)
		if s, ok := v.(string); ok {
			return s
		}
		if n, ok := v.(json.Number); ok {
			return n
		}
		return nil
	}
	return oj{
		{"version", strVal("version")},
		{"situation_id", strVal("situation_id")},
		{"as_of", strVal("as_of")},
		{"tf_agreement_source", strVal("tf_agreement_source")},
		{"confluence_source", strVal("confluence_source")},
		{"bias_d1_source", strVal("bias_d1_source")},
		{"bias_h4_source", strVal("bias_h4_source")},
		{"used", used},
		{"ignored", ignored},
		{"irrelevant", irrelevant},
	}
}

// ------------------------------------------------------------ the verdict

type verdict struct {
	decision        string
	direction       int
	expectedR       *float64
	confidence      float64
	confidenceBasis string
	expectedRBasis  string
	marketState     oj
	structure       *structure
	reason          string
	reasonCategory  int
	floorResult     oj // nil when the decision carries none
}

func verdictFromStructure(st *structure, candidate map[string]any, decision map[string]any) (*verdict, error) {
	direction := exactDirection(get(candidate, "direction"))
	// A reversal candidate (PlaybookSpec.reversal, carried on
	// the candidate by the runner): the trade is entered
	// BECAUSE price turned at the zone/level, so disagreement
	// with recent structure is the premise, not evidence
	// against it.
	reversal, _ := get(candidate, "reversal").(bool)
	// The entry and stop come from the CANDIDATE, exactly
	// like the Python verdict_from_structure — the
	// structure's own entry_level/stop_level are a record
	// of the same levels, never the source (a structure
	// built without them, like the tie-break fixtures, has
	// them absent — the candidate is what is being judged).
	entry := optFloat(get(candidate, "entry"))
	stop := optFloat(get(candidate, "stop"))
	var stopDist *float64
	if entry != nil && stop != nil {
		d := math.Abs(*entry - *stop)
		stopDist = &d
	}

	marketState := oj{
		{"structure", st.phase},
		{"bias_d1", intOrNil(st.biasD1)},
		{"bias_h4", intOrNil(st.biasH4)},
		{"displacement", st.displacement},
		{"displacement_direction", st.displacementDirection},
		{"displacement_atr", fOrNil(st.displacementATR)},
		{"acceptance", st.acceptance},
		{"follow_through", st.followThrough},
		{"retracement_frac", fOrNil(st.retracementFrac)},
		{"session", strOrNilVal(st.session)},
		{"adr_pct", fOrNil(st.adrPct)},
		{"asymmetry_total", fOrNil(st.asymmetryTotal)},
		{"asymmetry_floor", fOrNil(st.asymmetryFloor)},
		{"asymmetry_flipped", st.asymmetryFlipped},
		{"room_r", fOrNil(st.roomR)},
	}
	if st.situation != nil {
		marketState = append(marketState, ojPair{"situation", st.situation})
	}
	if st.marketContext != nil {
		marketState = append(marketState,
			ojPair{"market_context", marketContextSummary(st.marketContext)})
	}
	// The D1+H4 anchor (gs-core v0.3 port): the structure's
	// own anchor when it carries one, else the anchor derived
	// from the structure's biases + its snapshot (hand-built
	// structures). Named in the record, never a vote.
	anchorRaw := st.anchor
	if anchorRaw == nil {
		anchorRaw = ojBytes(deriveAnchor(st, direction))
	}
	marketState = append(marketState, ojPair{"anchor", anchorRaw})
	anchorAction, anchorSide := anchorActionSide(anchorRaw)

	block := func(decision string, category int, reason string, supported int, expectedR *float64, confidence float64, confidenceBasis, expectedRBasis string) *verdict {
		// An abstain against the anchor names it — the same
		// shape as the P1 conflict clause. Invalid geometry
		// is the one abstain that does NOT go through the
		// Python _block (the early return has no trade to
		// judge), so the clause stays off it here too.
		if decision == "abstain" && anchorAction == "against" &&
			category != catInvalidGeometry {
			reason += fmt.Sprintf(" — D1+H4 anchor %+d against the candidate", anchorSide)
		}
		return &verdict{
			decision: decision, direction: supported,
			expectedR: expectedR, confidence: confidence,
			confidenceBasis: confidenceBasis,
			expectedRBasis:  expectedRBasis,
			marketState:     marketState, structure: st,
			reason: reason, reasonCategory: category,
		}
	}

	// 1. Trade-existence: envelope prices, stop on the
	// adverse side, distance above the float-noise floor
	// and within magnitude (judgment._geometry_ok).
	geoOK := direction == 1 || direction == -1
	if geoOK {
		if entry == nil || stop == nil ||
			*entry < 1e-4 || *entry > 1e7 ||
			*stop < 1e-4 || *stop > 1e7 {
			geoOK = false
		} else {
			dist := (*entry - *stop) * float64(direction)
			geoOK = dist > *entry*1e-9 && dist <= *entry
		}
	}
	if !geoOK {
		return block("abstain", catInvalidGeometry,
			"invalid geometry: direction/entry/stop missing or stop distance is zero — there is no trade to judge",
			0, nil, 0.0,
			"invalid geometry — no trade to judge (confidence 0.0, not a calibrated probability)",
			"absent — no target or room measured; not a calibrated expectation"), nil
	}

	// 2. The scenarios compete on the evidence. For a
	// reversal candidate the voting reads exclude context
	// reads against the candidate (tf_agreement / htf_bias):
	// they stay on the record as evidence but do not decide
	// the verdict, because the reversal's premise IS
	// disagreement with recent structure. Context reads FOR
	// the candidate still count. `present` stays the count
	// of ALL measured reads (the count floor and the
	// confidence share read the whole evidence base).
	isContext := func(name string) bool {
		return name == "tf_agreement" || name == "htf_bias"
	}
	var votingReads []read
	for _, r := range st.reads {
		if reversal && isContext(r.name) && r.direction == -direction {
			continue
		}
		votingReads = append(votingReads, r)
	}
	longSupport := 0
	shortSupport := 0
	for _, r := range votingReads {
		if r.direction == 1 {
			longSupport++
		} else if r.direction == -1 {
			shortSupport++
		}
	}
	present := len(st.reads)
	supported := 0
	switch {
	case longSupport > shortSupport:
		supported = 1
	case shortSupport > longSupport:
		supported = -1
	}
	// Whether the TF agreement had a majority that did NOT
	// vote because the HTFs are all absent: the verdict
	// names the missing structure read instead of claiming
	// a direction from it.
	tfNoVoteHTF := false
	if tfAgRaw := st.tfAgreement; tfAgRaw != nil {
		var tfAg map[string]any
		if err := json.Unmarshal(tfAgRaw, &tfAg); err == nil {
			if maj := exactDirection(get(tfAg, "majority")); maj != 0 && !tfAgreementVotes(tfAg, maj, direction) {
				tfNoVoteHTF = true
			}
		}
	}
	tfHTFNote := ""
	if tfNoVoteHTF {
		tfHTFNote = " — TF agreement did not vote: D1/H4/H1 all absent (no measured bias), so there is no structure read"
	}
	tieBroken := false
	if supported == 0 && present > 0 {
		var forReads, againstReads []read
		for _, r := range votingReads {
			if r.direction == direction {
				forReads = append(forReads, r)
			} else if r.direction == -direction {
				againstReads = append(againstReads, r)
			}
		}
		var reactionFor []read
		for _, r := range forReads {
			if r.name == "displacement" || r.name == "acceptance" || r.name == "follow_through" {
				reactionFor = append(reactionFor, r)
			}
		}
		allBias := len(againstReads) > 0
		for _, r := range againstReads {
			if r.name != "htf_bias" {
				allBias = false
			}
		}
		if len(reactionFor) > 0 && allBias {
			supported = direction
			tieBroken = true
		}
	}
	agreeing := 0
	if supported == 1 {
		agreeing = longSupport
	} else if supported == -1 {
		agreeing = shortSupport
	}
	// 3. Confidence: the agreement share of the reads, capped —
	// the read-share is a measurement of agreement, never a
	// calibrated probability (no out-of-sample calibration of
	// the read-share against realized outcomes exists yet),
	// so no verdict ever reports a silent 1.0.
	confidence := 0.0
	confidenceBasis := "no measured reads — confidence 0.0"
	if present > 0 {
		share := float64(agreeing) / float64(present)
		if share > confidenceUncalibratedCap {
			share = confidenceUncalibratedCap
		}
		confidence = pyRound(share, 4)
		confidenceBasis = "read-share " + intStr(agreeing) + "/" +
			intStr(present) + ", capped at " +
			pyStr(confidenceUncalibratedCap) +
			" — uncalibrated: no out-of-sample calibration of the read-share against realized outcomes exists yet"
	}

	// 4. The target's geometric R: a first-structural-target
	// over stop, or the journey room when no target is
	// measured.  A geometry, never a calibrated expectation of
	// realized R.
	var expectedR *float64
	expectedRBasis := "absent — no target or room measured; not a calibrated expectation"
	var rawR *float64
	if st.targetLevel != nil && *st.targetLevel > 0 &&
		stopDist != nil && *stopDist != 0 &&
		(*st.targetLevel-*entry)*float64(direction) > 0 {
		r := math.Abs(*st.targetLevel-*entry) / *stopDist
		rawR = &r
		expectedRBasis = "geometric — first structural target over stop; not a calibrated expectation of realized R (no out-of-sample realized-R calibration exists yet)"
	} else if st.roomR != nil && *st.roomR > 0 {
		r := *st.roomR
		rawR = &r
		expectedRBasis = "geometric — journey room; not a calibrated expectation of realized R (no out-of-sample realized-R calibration exists yet)"
	}
	if rawR != nil {
		// Finite and capped at 20R, named (judgment.py).
		if math.IsNaN(*rawR) || math.IsInf(*rawR, 0) ||
			*rawR > 20.0 {
			r := 20.0
			expectedR = &r
			expectedRBasis += "; capped at 20R"
		} else {
			r := pyRound(*rawR, 4)
			expectedR = &r
		}
	}

	var reactionFor []read
	for _, r := range st.reads {
		if (r.name == "displacement" || r.name == "acceptance" || r.name == "follow_through") && r.direction == direction {
			reactionFor = append(reactionFor, r)
		}
	}
	side := "LONG"
	if direction == -1 {
		side = "SHORT"
	}
	supportedSide := "none"
	if supported == 1 {
		supportedSide = "LONG"
	} else if supported == -1 {
		supportedSide = "SHORT"
	}
	readsText := readsTextOf(st.reads)

	if supported == 0 && present == 0 {
		return block("abstain", catRegime,
			"no measured direction ("+readsText+") — no reads measured; the evidence supports neither side and there is no trade to take"+tfHTFNote,
			supported, expectedR, confidence, confidenceBasis, expectedRBasis), nil
	}
	if reversal && supported == 0 && len(votingReads) == 0 {
		return block("abstain", catQuality,
			"no voting evidence for a reversal ("+readsText+") — the only measured reads are context disagreement and the reaction at the level has not answered; a reversal needs its rejection at the zone to confirm it"+tfHTFNote,
			supported, expectedR, confidence, confidenceBasis, expectedRBasis), nil
	}
	if supported == 0 {
		return block("abstain", catRegime,
			"no measured direction ("+readsText+") — the reads split evenly; the evidence conflicts and supports both scenarios",
			supported, expectedR, confidence, confidenceBasis, expectedRBasis), nil
	}
	if supported != direction {
		return block("abstain", catDirection,
			"structure reads "+supportedSide+" ("+readsText+") — the candidate is "+side+" and fights the measured direction",
			supported, expectedR, confidence, confidenceBasis, expectedRBasis), nil
	}
	if len(reactionFor) == 0 {
		return block("abstain", catQuality,
			"structure reads "+side+" but no reaction read confirms it ("+readsText+") — displacement / acceptance / follow-through have not shown the move",
			supported, expectedR, confidence, confidenceBasis, expectedRBasis), nil
	}
	if present < 2 {
		return block("abstain", catRegime,
			"too little evidence: "+intStr(present)+" read measured ("+readsText+") — a take needs at least 2 measured reads",
			supported, expectedR, confidence, confidenceBasis, expectedRBasis), nil
	}
	payoffText := ""
	if expectedR != nil {
		payoffText = "payoff " + pyStr(*expectedR) + "R to the first structural target"
	} else {
		payoffText = "no first target measured — the trade rides its stop and the room"
	}
	tieNote := ""
	if tieBroken {
		tieNote = " — tie broken by the reaction read (HTF bias dissents as evidence, never a block)"
	}
	return block("take", catQuality,
		"structure reads "+side+": "+readsText+" — the candidate agrees with the supported scenario on "+intStr(len(reactionFor))+" reaction read(s); "+payoffText+tieNote,
		supported, expectedR, confidence, confidenceBasis, expectedRBasis), nil
}

func readsTextOf(reads []read) string {
	if len(reads) == 0 {
		return "no reads measured"
	}
	parts := make([]string, 0, len(reads))
	for _, r := range reads {
		dir := "—"
		if r.direction == 1 {
			dir = "LONG"
		} else if r.direction == -1 {
			dir = "SHORT"
		}
		parts = append(parts, r.name+" "+dir+" ("+r.note+")")
	}
	return strings.Join(parts, "; ")
}

func intOrNil(p *int) any {
	if p == nil {
		return nil
	}
	return *p
}

func fOrNil(p *float64) any {
	if p == nil {
		return nil
	}
	return *p
}

func strOrNilVal(p *string) any {
	if p == nil {
		return nil
	}
	return *p
}

// ------------------------------------------------------------ the verdict, ordered JSON

func (st *structure) toOJ() oj {
	reads := make([]any, 0, len(st.reads))
	for _, r := range st.reads {
		reads = append(reads, oj{
			{"name", r.name},
			{"direction", r.direction},
			{"note", r.note},
		})
	}
	bars := make([]any, 0, len(st.bars))
	for _, b := range st.bars {
		bars = append(bars, oj{
			{"t", b.t},
			{"o", b.o},
			{"h", b.h},
			{"l", b.l},
			{"c", b.c},
		})
	}
	out := oj{
		{"displacement", st.displacement},
		{"displacement_direction", st.displacementDirection},
		{"displacement_atr", fOrNil(st.displacementATR)},
		{"acceptance", st.acceptance},
		{"acceptance_direction", st.acceptanceDirection},
		{"acceptance_closes", st.acceptanceCloses},
		{"follow_through", st.followThrough},
		{"follow_through_direction", st.followThroughDir},
		{"retracement_frac", fOrNil(st.retracementFrac)},
		{"phase", st.phase},
		{"bias_d1", intOrNil(st.biasD1)},
		{"bias_h4", intOrNil(st.biasH4)},
		{"asymmetry_total", fOrNil(st.asymmetryTotal)},
		{"asymmetry_floor", fOrNil(st.asymmetryFloor)},
		{"asymmetry_flipped", st.asymmetryFlipped},
		{"room_r", fOrNil(st.roomR)},
		{"session", strOrNilVal(st.session)},
		{"adr_pct", fOrNil(st.adrPct)},
		{"entry_level", fOrNil(st.entryLevel)},
		{"stop_level", fOrNil(st.stopLevel)},
		{"target_level", fOrNil(st.targetLevel)},
		{"chart", oj{
			{"tf", strOrNilVal(st.chartTF)},
			{"bars", bars},
		}},
		{"reads", reads},
		{"chart_reads", rawOrEmptyObj(st.chartReads)},
		{"tf_agreement", rawOrEmptyObj(st.tfAgreement)},
		{"confluence", rawOrEmptyObj(st.confluence)},
		{"anchor", st.anchor},
	}
	if st.situation != nil {
		out = append(out, ojPair{"situation", st.situation})
	}
	if st.marketContext != nil {
		out = append(out, ojPair{"market_context", st.marketContext})
	}
	if st.census != nil {
		out = append(out, ojPair{"census", st.census})
	}
	return out
}

// rawOrEmptyObj: the Python to_dict writes {} for an absent
// chart_reads / tf_agreement / confluence.
func rawOrEmptyObj(raw json.RawMessage) any {
	if len(raw) == 0 {
		return oj{}
	}
	return raw
}

func (v *verdict) toOJ() oj {
	out := oj{
		{"mode", "live"},
		{"rung", "code"},
		{"decision", v.decision},
		{"direction", v.direction},
		{"expected_r", fOrNil(v.expectedR)},
		{"confidence", v.confidence},
		{"confidence_basis", v.confidenceBasis},
		{"expected_r_basis", v.expectedRBasis},
		{"market_state", v.marketState},
		{"structure", v.structure.toOJ()},
		{"reason", v.reason},
		{"reason_category", v.reasonCategory},
	}
	if v.floorResult != nil {
		out = append(out, ojPair{"floor_result", v.floorResult})
	}
	return out
}

// evaluate runs one judgment: measure + verdict + the gate
// stack's floor result riding the record as evidence — or,
// when the request carries a pre-measured structure, the
// verdict from that structure directly.
func evaluate(req *Request) (oj, error) {
	var st *structure
	var err error
	if len(req.Structure) > 0 {
		st, err = decodeStructure(req.Structure)
	} else {
		st, err = measureDecisionStructure(req)
	}
	if err != nil {
		return nil, err
	}
	vd, err := verdictFromStructure(st, req.Candidate, req.Decision)
	if err != nil {
		return nil, err
	}
	floorResult := getMap(req.Decision, "floor_result")
	if len(floorResult) > 0 {
		vd.floorResult = oj{
			{"floor", fOrNil(optFloat(get(floorResult, "floor")))},
			{"total", fOrNil(optFloat(get(floorResult, "total")))},
		}
	}
	return vd.toOJ(), nil
}

// decodeStructure reads a DecisionStructure.to_dict() back
// into the Go structure. Opaque evidence rides verbatim.
func decodeStructure(raw json.RawMessage) (*structure, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var d map[string]any
	if err := dec.Decode(&d); err != nil {
		return nil, fmt.Errorf("bad structure: %w", err)
	}
	st := &structure{
		displacement:     strVal2(get(d, "displacement")),
		acceptance:       strVal2(get(d, "acceptance")),
		followThrough:    strVal2(get(d, "follow_through")),
		phase:            strVal2(get(d, "phase")),
		asymmetryFlipped: boolOf(get(d, "asymmetry_flipped")),
	}
	var err error
	if st.displacementDirection, err = intOf(get(d, "displacement_direction")); err != nil {
		return nil, err
	}
	if st.acceptanceDirection, err = intOf(get(d, "acceptance_direction")); err != nil {
		return nil, err
	}
	if st.acceptanceCloses, err = intOf(get(d, "acceptance_closes")); err != nil {
		return nil, err
	}
	if st.followThroughDir, err = intOf(get(d, "follow_through_direction")); err != nil {
		return nil, err
	}
	st.displacementATR = optFloat(get(d, "displacement_atr"))
	st.retracementFrac = optFloat(get(d, "retracement_frac"))
	st.asymmetryTotal = optFloat(get(d, "asymmetry_total"))
	st.asymmetryFloor = optFloat(get(d, "asymmetry_floor"))
	st.roomR = optFloat(get(d, "room_r"))
	st.adrPct = optFloat(get(d, "adr_pct"))
	st.entryLevel = optFloat(get(d, "entry_level"))
	st.stopLevel = optFloat(get(d, "stop_level"))
	st.targetLevel = optFloat(get(d, "target_level"))
	st.biasD1 = biasOf(get(d, "bias_d1"))
	st.biasH4 = biasOf(get(d, "bias_h4"))
	if s, ok := get(d, "session").(string); ok {
		st.session = &s
	}
	st.situation = rawSub(raw, "situation")
	st.marketContext = rawSub(raw, "market_context")
	st.census = rawSub(raw, "census")
	st.anchor = rawSub(raw, "anchor")
	st.chartReads = rawSub(raw, "chart_reads")
	st.tfAgreement = rawSub(raw, "tf_agreement")
	st.confluence = rawSub(raw, "confluence")
	if chart := getMap(d, "chart"); chart != nil {
		if tf, ok := get(chart, "tf").(string); ok {
			st.chartTF = &tf
		}
		if bars, ok := get(chart, "bars").([]any); ok {
			for _, b := range bars {
				bm, _ := b.(map[string]any)
				if bm == nil {
					continue
				}
				cb := chartBar{t: get(bm, "t")}
				if v, ok := fnum(get(bm, "o")); ok {
					cb.o = v
				}
				if v, ok := fnum(get(bm, "h")); ok {
					cb.h = v
				}
				if v, ok := fnum(get(bm, "l")); ok {
					cb.l = v
				}
				if v, ok := fnum(get(bm, "c")); ok {
					cb.c = v
				}
				st.bars = append(st.bars, cb)
			}
		}
		if st.bars == nil {
			st.bars = []chartBar{}
		}
	}
	if reads, ok := get(d, "reads").([]any); ok {
		for _, r := range reads {
			rm, _ := r.(map[string]any)
			if rm == nil {
				continue
			}
			dir, _ := intOf(get(rm, "direction"))
			note, _ := get(rm, "note").(string)
			name, _ := get(rm, "name").(string)
			st.reads = append(st.reads, read{name, dir, note})
		}
	}
	return st, nil
}

func strVal2(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func intOf(v any) (int, error) {
	if v == nil {
		return 0, nil
	}
	return pyInt(v)
}
