package claude_test

import (
	"context"
	"os/exec"
	"strings"
	"testing"
	"time"

	"github.com/looseleafgallery/boxstep/internal/reader"
)

// Seed the real CLI through its public entry points. No harness or terminal runs.
func TestReaderAfterSessionEnd(t *testing.T) {
	home := t.TempDir()
	for _, k := range []string{"HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"} {
		t.Setenv(k, home+"/"+k)
	}
	t.Setenv("CLAUDE_CODE_SESSION_ID", "")
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	c := reader.Client{Path: "../../core/boxstep.py"}
	run := func(input string, args ...string) {
		t.Helper()
		cmd := exec.CommandContext(ctx, c.Path, args...)
		cmd.Stdin = strings.NewReader(input)
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("%v: %v: %s", args, err, out)
		}
	}
	run(`{"hook_event_name":"SessionStart","session_id":"demo","source":"startup","agent_type":"sample"}`, "hook", "claude-code")
	t.Setenv("CLAUDE_CODE_SESSION_ID", "demo")
	run(`{"question":"First?"}`, "propose")
	run(`{"question":"Revised?"}`, "propose", "--thread", "1")
	run("More detail", "context", "1")
	run(`{"question":"Second?"}`, "propose")
	run("", "blocked", "2", "--by", "1")
	run(`{"hook_event_name":"SessionEnd","session_id":"demo","reason":"other"}`, "hook", "claude-code")
	t.Setenv("CLAUDE_CODE_SESSION_ID", "")
	run("", "pin", "sample", "1")
	o, err := c.Overview(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if len(o.Agents) != 1 || o.Agents[0].Session != nil || len(o.Threads) != 2 || o.Pins != 1 {
		t.Fatalf("%+v", o)
	}
	first := reader.Ref{Agent: "sample", Number: "1"}
	second := reader.Ref{Agent: "sample", Number: "2"}
	card, err := c.Card(ctx, first)
	if err != nil {
		t.Fatal(err)
	}
	row := card.Thread
	if row.Session != nil || row.Version != 2 || row.Rev != 3 || row.Pin == nil || *row.Pin != "thread" || row.PinnedAt == nil {
		t.Fatalf("unexpected version or pin: %+v", row)
	}
	if len(row.HoldsUp) != 1 || row.HoldsUp[0] != second || len(card.Context) != 1 || card.Context[0].Text != "More detail" {
		t.Fatalf("%+v", card)
	}
	other, err := c.Card(ctx, second)
	if err != nil {
		t.Fatal(err)
	}
	if other.Thread.State != "blocked" || other.WaitsOn == nil || other.WaitsOn.Agent == nil || other.WaitsOn.Number == nil ||
		*other.WaitsOn.Agent != first.Agent || *other.WaitsOn.Number != first.Number {
		t.Fatalf("%+v", other)
	}
}
