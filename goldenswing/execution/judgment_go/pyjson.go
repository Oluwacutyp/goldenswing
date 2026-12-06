// Python-compatible float repr + ordered JSON writing.
//
// The verdict must come back byte-identical to the Python rung's
// verdict: Python json.dumps writes floats with repr (shortest
// round-trip, integral floats as "2.0"), escapes non-ASCII as
// \uXXXX, and preserves dict insertion order. encoding/json does
// none of those exactly (float64 2.0 marshals as "2", maps sort
// keys, HTML escaping is on by default), so this file owns the
// output encoding for the verdict. The input side still uses
// encoding/json (with UseNumber, so number literals survive).
package main

import (
	"bytes"
	"encoding/json"
	"math"
	"strconv"
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

// pyRound mirrors Python round(x, n): correctly-rounded decimal
// with ties to even, returned as the nearest float64. Go's
// FormatFloat with 'f' precision does the same correct rounding,
// so format-then-parse lands on the same float Python's round
// returns (both round the exact binary value).
func pyRound(x float64, n int) float64 {
	if math.IsNaN(x) || math.IsInf(x, 0) {
		return x
	}
	s := strconv.FormatFloat(x, 'f', n, 64)
	v, err := strconv.ParseFloat(s, 64)
	if err != nil {
		return x
	}
	return v
}

// pyStr mirrors Python str(float) / repr(float): shortest
// round-trip decimal, integral floats with ".0", exponent form
// for decimal exponent < -4 or >= 16 (Python's repr switch
// points). The shortest digits come from Go's 'e' rendering;
// this function only re-renders them in Python's shape — Go's
// 'g' would switch to exponent at the wrong threshold (e.g.
// 1e15 renders "1e+15" in Go, "1000000000000000.0" in Python).
func pyStr(x float64) string {
	if math.IsNaN(x) {
		return "nan"
	}
	if math.IsInf(x, 1) {
		return "inf"
	}
	if math.IsInf(x, -1) {
		return "-inf"
	}
	if x == 0 {
		if math.Signbit(x) {
			return "-0.0"
		}
		return "0.0"
	}
	// Shortest digits + decimal exponent, e.g. "-1.2345e+07".
	s := strconv.FormatFloat(x, 'e', -1, 64)
	neg := false
	if strings.HasPrefix(s, "-") {
		neg = true
		s = s[1:]
	}
	mant, expS, _ := strings.Cut(s, "e")
	exp, _ := strconv.Atoi(expS)
	digits := strings.Replace(mant, ".", "", 1)
	digits = strings.TrimRight(digits, "0")
	if digits == "" {
		digits = "0"
	}
	var out string
	switch {
	case exp >= 16 || exp < -4:
		// Scientific: first digit, rest as fraction if any.
		out = digits[:1]
		if len(digits) > 1 {
			out += "." + digits[1:]
		}
		out += "e"
		if exp >= 0 {
			out += "+"
		} else {
			out += "-"
		}
		ae := strconv.Itoa(exp)
		if exp < 0 {
			ae = ae[1:]
		}
		if len(ae) < 2 {
			ae = "0" + ae
		}
		out += ae
	case exp >= 0:
		// Fixed: decimal point after exp+1 digits.
		if len(digits) > exp+1 {
			out = digits[:exp+1] + "." + digits[exp+1:]
		} else {
			out = digits + strings.Repeat("0", exp+1-len(digits)) + ".0"
		}
	default:
		// -4 <= exp < 0: "0." + zeros + digits.
		out = "0." + strings.Repeat("0", -exp-1) + digits
	}
	if neg {
		return "-" + out
	}
	return out
}

// pyFmtF mirrors Python format(x, ".nf") / f"{x:.nf}": correctly
// rounded fixed-point with n decimals.
func pyFmtF(x float64, n int) string {
	if math.IsNaN(x) {
		return "nan"
	}
	if math.IsInf(x, 1) {
		return "inf"
	}
	if math.IsInf(x, -1) {
		return "-inf"
	}
	return strconv.FormatFloat(x, 'f', n, 64)
}

// pyJSONStr mirrors Python json.dumps(s) with the default
// ensure_ascii=True: " and \ escaped, control chars as \n \r \t
// \b \f or \u00XX, every non-ASCII code point as \uXXXX (astral
// as surrogate pairs).
func pyJSONStr(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			b.WriteString("\\\"")
		case '\\':
			b.WriteString("\\\\")
		case '\n':
			b.WriteString("\\n")
		case '\r':
			b.WriteString("\\r")
		case '\t':
			b.WriteString("\\t")
		case '\b':
			b.WriteString("\\b")
		case '\f':
			b.WriteString("\\f")
		default:
			if r < 0x20 || r > 0x7e {
				if r > 0xFFFF {
					hi, lo := utf16.EncodeRune(r)
					b.WriteString(`\u`)
					b.WriteString(hex4(uint16(hi)))
					b.WriteString(`\u`)
					b.WriteString(hex4(uint16(lo)))
				} else {
					b.WriteString(`\u`)
					b.WriteString(hex4(uint16(r)))
				}
			} else {
				b.WriteRune(r)
			}
		}
	}
	b.WriteByte('"')
	return b.String()
}

func hex4(v uint16) string {
	const digits = "0123456789abcdef"
	return string([]byte{digits[v>>12], digits[(v>>8)&0xf],
		digits[(v>>4)&0xf], digits[v&0xf]})
}

// --- ordered JSON values -------------------------------------------
//
// oj is an ordered JSON object: pairs in insertion order. The
// verdict, market_state and structure are built as oj so the
// output key order is the Python dict order, not sorted.

type oj []ojPair

type ojPair struct {
	k string
	v any
}

// ojVal renders a value the way Python json.dumps would: nil,
// bool, string, int, float64 (repr), json.Number (literal),
// json.RawMessage (verbatim), oj, []any.
func ojVal(b *bytes.Buffer, v any) {
	switch t := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		if t {
			b.WriteString("true")
		} else {
			b.WriteString("false")
		}
	case string:
		b.WriteString(pyJSONStr(t))
	case int:
		b.WriteString(strconv.Itoa(t))
	case int64:
		b.WriteString(strconv.FormatInt(t, 10))
	case float64:
		b.WriteString(pyStr(t))
	case json.Number:
		b.WriteString(t.String())
	case json.RawMessage:
		if len(t) == 0 {
			b.WriteString("null")
		} else {
			b.Write(t)
		}
	case oj:
		b.WriteByte('{')
		for i, p := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			b.WriteString(pyJSONStr(p.k))
			b.WriteByte(':')
			ojVal(b, p.v)
		}
		b.WriteByte('}')
	case []any:
		b.WriteByte('[')
		for i, e := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			ojVal(b, e)
		}
		b.WriteByte(']')
	default:
		// Fall back to encoding/json for anything else
		// (never hit for verdict values).
		raw, _ := json.Marshal(t)
		b.Write(raw)
	}
}

func ojBytes(v oj) []byte {
	var b bytes.Buffer
	ojVal(&b, v)
	return b.Bytes()
}

// utf8Valid reports whether s is valid UTF-8 (a broken string
// from the wire is replaced, never emitted raw).
func utf8Valid(s string) bool { return utf8.ValidString(s) }
