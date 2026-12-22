package main

import (
	"encoding/json"
	"math"
	"strings"
	"testing"
)

// The vectors here are hand-built from the Python test
// fixtures (tests/test_judgment_core.py): the same candidate /
// evidence / context / frame the Python tests use. The real
// differential proof is the Python-side test (it runs both
// rungs over the same inputs and diffs the verdicts); these
// Go tests pin the Go-side behavior so a regression shows
// here first.

func fptr(f float64) *float64 { return &f }

func TestPyRoundMatchesPython(t *testing.T) {
	// Python: round(2.675, 2) == 2.67 (banker's + binary),
	// round(0.125, 2) == 0.12, round(0.375, 2) == 0.38.
	cases := []struct {
		x    float64
		n    int
		want float64
	}{
		{2.675, 2, 2.67},
		{0.125, 2, 0.12},
		{0.375, 2, 0.38},
		{1.005, 2, 1.0},
		{2.5, 0, 2},
		{3.5, 0, 4},
		{0.3333, 3, 0.333},
		{1.0, 4, 1.0},
	}
	for _, c := range cases {
		if got := pyRound(c.x, c.n); got != c.want {
			t.Errorf("pyRound(%v, %d) = %v, want %v",
				c.x, c.n, got, c.want)
		}
	}
}

func TestPyStrMatchesPythonRepr(t *testing.T) {
	cases := []struct {
		x    float64
		want string
	}{
		{2.0, "2.0"},
		{0.333, "0.333"},
		{3900.0, "3900.0"},
		{0.0001, "0.0001"},
		{1e-5, "1e-05"},
		{1e15, "1000000000000000.0"},
		{1e16, "1e+16"},
		{123456789.0, "123456789.0"},
		{0.1, "0.1"},
		{72.0, "72.0"},
		{math.Copysign(0, -1), "-0.0"},
		{2.675, "2.675"},
		{0.6666666666666666, "0.6666666666666666"},
	}
	for _, c := range cases {
		if got := pyStr(c.x); got != c.want {
			t.Errorf("pyStr(%v) = %q, want %q", c.x, got, c.want)
		}
	}
}

func TestVerdictTakeShape(t *testing.T) {
	// Structure A from test_verdict_changes_with_structure:
	// displacement up, accepted closes, held, D1+H4 with.
	bars := make([]Bar, 0, 20)
	closes := []float64{3900, 3900, 3900, 3900, 3900, 3900,
		3900, 3900, 3900, 3900, 3900, 3900, 3900, 3900, 3900,
		3900, 3900, 3901, 3903, 3905}
	for i, c := range closes {
		o, h, l, cc := c-0.2, c+1.0, c-1.0, c
		bars = append(bars, Bar{T: i, O: &o, H: &h, L: &l, C: &cc})
	}
	reqJSON := `{
		"candidate": {"direction": 1, "entry": 3900.0, "stop": 3890.0,
			"targets": [3920.0], "asymmetry_score": 72.0},
		"evidence": {
			"observed": {"entry": 3900.0, "stop": 3890.0,
				"stop_dist": 10.0, "bias_d1": 1, "bias_h4": 1,
				"session_bucket": "overlap"},
			"inferred": {"score_total": 72.0, "score_flipped": false,
				"regime": "clean_trend", "room_r": 2.0}},
		"context": {"regime": "up/clean_trend/normal/accumulation/overlap",
			"adr_pct": 40.0, "session": "overlap"},
		"decision": {"floor_result": {"floor": 55.0, "total": 72.0}},
		"entry_tf": "H1", "chart_tf": "H1", "bars": ` +
		barsJSON(bars) + `}`
	dec := json.NewDecoder(strings.NewReader(reqJSON))
	dec.UseNumber()
	var req Request
	if err := dec.Decode(&req); err != nil {
		t.Fatalf("decode: %v", err)
	}
	verdict, err := evaluate(&req)
	if err != nil {
		t.Fatalf("evaluate: %v", err)
	}
	var out map[string]any
	if err := json.Unmarshal(ojBytes(verdict), &out); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if out["decision"] != "take" {
		t.Errorf("decision = %v, want take (full: %s)",
			out["decision"], ojBytes(verdict))
	}
	if out["direction"] != float64(1) {
		t.Errorf("direction = %v, want 1", out["direction"])
	}
	if out["expected_r"] != float64(2) {
		t.Errorf("expected_r = %v, want 2.0", out["expected_r"])
	}
}

func barsJSON(bars []Bar) string {
	raw, _ := json.Marshal(bars)
	return string(raw)
}

// The judgment-veto fix (owner case 2026-12-11): a TF
// agreement with the HTFs (D1/H4/H1) all absent does not vote,
// and for a reversal candidate context reads against it are
// evidence, never votes. Pinned here at the verdict level so
// a regression shows on the Go rung first.
func TestVerdictReversalAndHTF(t *testing.T) {
	tfLive := json.RawMessage(`{"agree": [], "conflict": ["M30","M15","M5"], "absent": ["D1","H4","H1"], "majority": -1, "note": "0 TFs agree (none), 3 conflict (M30,M15,M5), 3 absent (D1,H4,H1)"}`)
	tfHTF := json.RawMessage(`{"agree": [], "conflict": ["D1","H4","M30","M15","M5"], "absent": ["H1"], "majority": -1, "note": "0 TFs agree (none), 5 conflict (D1,H4,M30,M15,M5), 1 absent (H1)"}`)
	rejection := []read{
		{"displacement", -1, "strong 1.2 ATR"},
		{"acceptance", 1, "2/2 closes beyond the level"},
		{"follow_through", 1, "leg held (retraced 0.25)"},
	}
	mkCand := func(reversal bool) map[string]any {
		return map[string]any{
			"direction": float64(1), "entry": 3683.44,
			"stop": 3682.53, "targets": []any{3689.64},
			"asymmetry_score": 35.34, "reversal": reversal,
		}
	}
	cases := []struct {
		name       string
		reads      []read
		tfAg       json.RawMessage
		reversal   bool
		wantDec    string
		wantCat    int
		wantSubstr string
	}{
		{"reversal with rejection, HTFs absent",
			append(append([]read{}, rejection...),
				read{"tf_agreement", -1, "0 TFs agree (none), 3 conflict (M30,M15,M5), 3 absent (D1,H4,H1)"}),
			tfLive, true, "take", catQuality, ""},
		{"reversal with rejection, HTFs present and against",
			append(append([]read{}, rejection...),
				read{"tf_agreement", -1, "0 TFs agree (none), 5 conflict (D1,H4,M30,M15,M5), 1 absent (H1)"}),
			tfHTF, true, "take", catQuality, ""},
		{"continuation with rejection, HTFs present and against",
			append(append([]read{}, rejection...),
				read{"tf_agreement", -1, "0 TFs agree (none), 5 conflict (D1,H4,M30,M15,M5), 1 absent (H1)"}),
			tfHTF, false, "abstain", catRegime, "split evenly"},
		{"reversal, only context against, HTFs absent",
			[]read{{"tf_agreement", -1, "0 TFs agree (none), 3 conflict (M30,M15,M5), 3 absent (D1,H4,H1)"}},
			tfLive, true, "abstain", catQuality,
			"no voting evidence for a reversal"},
		{"reversal, only context against, HTFs present",
			[]read{{"tf_agreement", -1, "0 TFs agree (none), 5 conflict (D1,H4,M30,M15,M5), 1 absent (H1)"}},
			tfHTF, true, "abstain", catQuality,
			"no voting evidence for a reversal"},
		{"continuation, leg + HTF agreement SHORT",
			[]read{{"displacement", -1, "strong 1.2 ATR"},
				{"tf_agreement", -1, "0 TFs agree (none), 5 conflict (D1,H4,M30,M15,M5), 1 absent (H1)"}},
			tfHTF, false, "abstain", catDirection,
			"fights the measured direction"},
	}
	for _, c := range cases {
		st := &structure{
			phase: "reversal", displacement: "strong",
			displacementDirection: -1,
			acceptance:            "accepted", acceptanceDirection: 1,
			acceptanceCloses: 2, followThrough: "held",
			followThroughDir: 1, tfAgreement: c.tfAg,
			reads: c.reads,
		}
		vd, err := verdictFromStructure(st, mkCand(c.reversal),
			map[string]any{})
		if err != nil {
			t.Fatalf("%s: verdict error: %v", c.name, err)
		}
		if vd.decision != c.wantDec {
			t.Errorf("%s: decision = %q, want %q (reason: %s)",
				c.name, vd.decision, c.wantDec, vd.reason)
		}
		if vd.reasonCategory != c.wantCat {
			t.Errorf("%s: category = %d, want %d (reason: %s)",
				c.name, vd.reasonCategory, c.wantCat, vd.reason)
		}
		if c.wantSubstr != "" && !strings.Contains(vd.reason, c.wantSubstr) {
			t.Errorf("%s: reason %q lacks %q",
				c.name, vd.reason, c.wantSubstr)
		}
	}
	// The live case as recorded: the measure gates the
	// HTF-absent agreement out, so no read joins `reads` at
	// all — the verdict names the missing structure read
	// instead of claiming a direction from it.
	st := &structure{
		phase: "trend", tfAgreement: tfLive,
		reads: []read{},
	}
	vd, err := verdictFromStructure(st, mkCand(true), map[string]any{})
	if err != nil {
		t.Fatalf("live case: verdict error: %v", err)
	}
	if vd.decision != "abstain" || vd.reasonCategory != catRegime {
		t.Errorf("live case: decision=%q category=%d, want abstain/%d",
			vd.decision, vd.reasonCategory, catRegime)
	}
	if !strings.Contains(vd.reason,
		"TF agreement did not vote: D1/H4/H1 all absent") {
		t.Errorf("live case: reason %q lacks the HTF note", vd.reason)
	}
	if strings.Contains(vd.reason, "structure reads SHORT") {
		t.Errorf("live case: reason %q still claims a structure direction",
			vd.reason)
	}
}

func census2115() map[string]any {
	// The owner's Dec-11 21:15 UTC card census, verbatim: inv
	// H&S LONG active vs premium "shorts only" vs two H&S
	// SHORT broken.  The design nets it to TWO SHORT reads.
	return map[string]any{
		"status": "recorded",
		"chart_patterns": map[string]any{
			"status": "recorded",
			"active": []any{
				map[string]any{"kind": "head_shoulders", "direction": float64(-1), "status": "broken", "neckline": 3769.70, "target": 3736.30},
				map[string]any{"kind": "double_bottom", "direction": float64(1), "status": "broken", "neckline": 3658.57, "target": 3675.87},
				map[string]any{"kind": "head_shoulders", "direction": float64(-1), "status": "broken", "neckline": 3707.33, "target": 3674.51},
				map[string]any{"kind": "inv_head_shoulders", "direction": float64(1), "status": "active", "neckline": 3733.88, "target": 3784.44},
			},
		},
		"premium_discount": map[string]any{
			"status": "recorded", "zone": "premium", "eq": 3718.5,
			"allowed_direction": float64(-1),
			"detail":            "EQ 3718.5, price 3726.1 in premium (shorts only)",
		},
		"breaker_blocks":    map[string]any{"status": "recorded", "count": float64(4)},
		"mitigation_blocks": map[string]any{"status": "recorded", "count": float64(2)},
		"relative_strength": map[string]any{"status": "unavailable"},
		"candles": map[string]any{
			"status":    "recorded",
			"engulfing": map[string]any{"direction": float64(0)},
			"taxonomy": []any{
				map[string]any{"name": "evening_star", "direction": float64(-1), "bars_ago": float64(9)},
				map[string]any{"name": "dragonfly_doji", "direction": float64(1), "bars_ago": float64(8)},
				map[string]any{"name": "piercing_line", "direction": float64(1), "bars_ago": float64(6)},
				map[string]any{"name": "gravestone_doji", "direction": float64(-1), "bars_ago": float64(3)},
				map[string]any{"name": "doji", "direction": float64(0), "bars_ago": float64(0)},
			},
		},
	}
}

func TestCensusReads2115RecordedOnly(t *testing.T) {
	// 2026-12-12 re-measure: premium/discount + taxonomy failed
	// confirmation on the full inversion population, so the
	// 21:15 census casts NO read; every family is recorded-only
	// with its measured reason.
	reads, block := censusReads(census2115())
	if len(reads) != 0 {
		t.Fatalf("2115 census: %d reads, want 0: %+v", len(reads), reads)
	}
	bs := ojBytes(block)
	var decoded map[string]any
	if err := json.Unmarshal(bs, &decoded); err != nil {
		t.Fatalf("census block unmarshal: %v", err)
	}
	if decoded["status"] != "recorded" {
		t.Errorf("block status = %v, want recorded", decoded["status"])
	}
	voted, _ := decoded["voted"].([]any)
	if len(voted) != 0 {
		t.Errorf("block voted = %v, want []", voted)
	}
	ro, _ := decoded["recorded_only"].(map[string]any)
	for _, fam := range []string{"chart_patterns", "premium_discount", "named_candlestick_taxonomy", "breaker_blocks", "mitigation_blocks", "relative_strength", "engulfing"} {
		if _, ok := ro[fam]; !ok {
			t.Errorf("block recorded_only lacks %s", fam)
		}
	}
}

func TestCensusReadsForeignScaleAndTwinKeys(t *testing.T) {
	// Census11b: foreign-scale prices and extra vote/twin
	// keys are not a recorded census on either rung.
	for _, mutate := range []func(map[string]any){
		func(c map[string]any) {
			c["premium_discount"].(map[string]any)["eq"] = 3718500.0
		},
		func(c map[string]any) { c["votes"] = []any{1.0} },
		func(c map[string]any) {
			c["chart_pattern"] = map[string]any{"status": "recorded"}
		},
	} {
		c := census2115()
		mutate(c)
		reads, block := censusReads(c)
		if len(reads) != 0 {
			t.Errorf("forged census: %d reads, want 0", len(reads))
		}
		if !strings.Contains(string(ojBytes(block)),
			`"status":"not_recorded"`) {
			t.Errorf("forged census block = %s, want not_recorded",
				ojBytes(block))
		}
	}
	_, block := censusReads(map[string]any{
		"status": "not_recorded",
		"reason": "passphrase=QWERTYUIOPASDFGHJKLZ",
	})
	if strings.Contains(string(ojBytes(block)), "QWERTY") {
		t.Errorf("secret reason rode block: %s", ojBytes(block))
	}
	// Plain secret phrase (judge12c) rides no further.
	_, block = censusReads(map[string]any{
		"status": "not_recorded",
		"reason": "private key is QWERTYUIOPASDFGHJKLZ",
	})
	if strings.Contains(string(ojBytes(block)), "QWERTY") {
		t.Errorf("plain secret reason rode block: %s",
			ojBytes(block))
	}
}

func TestCensusReadsAbsentAndComplements(t *testing.T) {
	reads, block := censusReads(nil)
	if len(reads) != 0 {
		t.Errorf("nil census: %d reads, want 0", len(reads))
	}
	bs := ojBytes(block)
	if !strings.Contains(string(bs), `"status":"absent"`) {
		t.Errorf("nil census block = %s, want status absent", bs)
	}
	discount := map[string]any{
		"status": "recorded",
		"premium_discount": map[string]any{
			"status": "recorded", "zone": "discount", "eq": 4137.0,
			"allowed_direction": float64(1),
		},
		"candles": map[string]any{"taxonomy": []any{}},
	}
	reads, _ = censusReads(discount)
	if len(reads) != 0 {
		t.Errorf("discount census: %+v, want no reads (recorded-only)", reads)
	}
}

// The canonical Wilder ATR seam (live/atr.py, unified
// 9a224e1): textbook seeding, <14 bars unmeasured, pandas
// EWM skip semantics for non-finite true ranges. The Go rung
// kept the pre-unification causal-EWM ruler after Python
// moved; these pin atrLast to the canonical ruler directly.
func TestAtrLastCanonicalWilder(t *testing.T) {
	// Bars with flat closes and the given ranges: every true
	// range equals its bar's range (prev_close is the flat
	// close, inside the range; bar 0 reads its own close).
	mk := func(ranges ...float64) []Bar {
		bars := make([]Bar, len(ranges))
		for i, r := range ranges {
			o, h, l, c := 3899.8, 3900+r/2, 3900-r/2, 3900.0
			bars[i] = Bar{T: i, O: &o, H: &h, L: &l, C: &c}
		}
		return bars
	}
	flat := func(n int, r float64) []float64 {
		out := make([]float64, n)
		for i := range out {
			out[i] = r
		}
		return out
	}
	near := func(name string, bars []Bar, want float64) {
		t.Helper()
		got := atrLast(bars)
		if got == nil {
			t.Errorf("%s: atrLast = nil, want %v", name, want)
			return
		}
		if math.Abs(*got-want) > 1e-12 {
			t.Errorf("%s: atrLast = %v, want %v",
				name, *got, want)
		}
	}
	// Fewer than 14 bars is unmeasured, however strong the
	// leg — the old EWM ruler measured from 2 bars.
	if got := atrLast(mk(flat(13, 2)...)); got != nil {
		t.Errorf("13 bars: atrLast = %v, want nil", *got)
	}
	if got := atrLast(mk(flat(2, 2)...)); got != nil {
		t.Errorf("2 bars: atrLast = %v, want nil", *got)
	}
	// The seed bar: mean of the first 14 true ranges.
	near("seed", mk(flat(14, 2)...), 2)
	seedRanges := append(flat(13, 2), 30)
	near("seed mean", mk(seedRanges...), 4)
	// Recursion: (13*2 + 16)/14 = 3.
	near("recursion", mk(append(flat(14, 2), 16)...), 3)
	// Zero range: ATR 0 is unmeasured, never a divisor.
	if got := atrLast(mk(flat(20, 0)...)); got != nil {
		t.Errorf("zero range: atrLast = %v, want nil", *got)
	}
	// A NaN high inside the seed window: the seed is
	// non-finite and skipped; the first finite true range
	// after bar 13 seeds the recursion.
	bars := mk(flat(20, 2)...)
	bars[5].H = nil
	near("nan seed recovery", bars, 2)
	// A NaN true range inside the recursion is skipped,
	// the last honest ATR carrying (live/atr.py current
	// ruler): [seed 2, NaN, TR 4] lands on the held-flat
	// (13*2+4)/14. The old pandas-EWM decay pin
	// (2.153005464480874) was factually wrong about the
	// Python reference after atr.py moved (intel5c).
	bars = mk(append(flat(14, 2), 2, 4)...)
	bars[14].H = nil
	near("nan recursion skip", bars, 30.0/14.0)
	// The open never enters the true range.
	bars = mk(flat(20, 2)...)
	for i := range bars {
		bars[i].O = nil
	}
	near("nil opens ignored", bars, 2)
}
