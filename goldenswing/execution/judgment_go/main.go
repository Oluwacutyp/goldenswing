// gsjudgment — the GoldenSwing judgment core as a one-shot
// command: one evaluation per process.
//
//	gsjudgment < request.json > verdict.json
//
// The request is one judgment evaluation (candidate, evidence,
// context, decision, reader, entry-clock bars); the verdict is
// the code verdict, byte-identical to the Python rung's verdict
// for the same inputs. Exit 0 with the verdict on stdout, or
// non-zero with the failure on stderr (the Python caller falls
// back to the Python rung — a failed rung never decides a trade
// by failing).
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
)

func main() {
	if err := run(os.Stdin, os.Stdout); err != nil {
		fmt.Fprintf(os.Stderr, "gsjudgment: %v\n", err)
		os.Exit(1)
	}
}

func run(in io.Reader, out io.Writer) error {
	raw, err := io.ReadAll(in)
	if err != nil {
		return err
	}
	raw = bytes.TrimSpace(raw)
	if len(raw) == 0 {
		return fmt.Errorf("empty request")
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	var req Request
	if err := dec.Decode(&req); err != nil {
		return fmt.Errorf("bad request JSON: %w", err)
	}
	// The verbatim reader/evidence bytes (the decoded maps
	// lose key order; the echo must keep it — see rawSub).
	var top map[string]json.RawMessage
	if err := json.Unmarshal(raw, &top); err == nil {
		req.readerRaw = top["reader"]
		req.evidenceRaw = top["evidence"]
	}
	verdict, err := evaluate(&req)
	if err != nil {
		return err
	}
	if _, err := out.Write(ojBytes(verdict)); err != nil {
		return err
	}
	if _, err := out.Write([]byte("\n")); err != nil {
		return err
	}
	return nil
}
