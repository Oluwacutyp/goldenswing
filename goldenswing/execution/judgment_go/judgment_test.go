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
