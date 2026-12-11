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
			acceptance: "accepted", acceptanceDirection: 1,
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
