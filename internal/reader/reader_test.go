package reader

import (
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"testing"
	"time"
)

// Stand in for a CLI at a path containing spaces. Never interpret the caller's arguments.
func fixture(t *testing.T, body string) Client {
	t.Helper()
	path := filepath.Join(t.TempDir(), "fake boxstep")
	if err := os.WriteFile(path, []byte("#!/usr/bin/env python3\nimport sys, time\n"+body), 0700); err != nil {
		t.Fatal(err)
	}
	return Client{Path: path}
}

func TestViews(t *testing.T) {
	c := fixture(t, `assert sys.argv[1:] in (["overview", "--json"], ["card", "peer", "1", "--json"])
print(open("testdata/" + sys.argv[1] + ".json").read())`)
	ctx := context.Background()
	o, err := c.Overview(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if len(o.Threads) != 2 || len(o.Agents) != 2 || o.Pins != 1 {
		t.Fatalf("%+v", o)
	}
	a := o.Agents[0]
	if a.Handle != "sample.2" || a.Session != nil || a.PinnedAt == nil || a.Workspace == nil || *a.PinnedAt != 123.5 || *a.Workspace != "demo" {
		t.Fatalf("%+v", a)
	}
	row := o.Threads[0]
	ref := Ref{"peer", "1"}
	if row.Ref != (Ref{"sample.2", "7"}) || row.Version != 2 || row.Rev != 4 || !row.Ready || row.Pin == nil || row.PinnedAt == nil ||
		*row.Pin != "agent" ||
		*row.PinnedAt != 123.5 || !reflect.DeepEqual(row.HoldsUp, []Ref{ref}) {
		t.Fatalf("%+v", row)
	}
	card, err := c.Card(ctx, ref)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(card.Thread, o.Threads[1]) || card.WaitsOn == nil || card.WaitsOn.Agent == nil || card.WaitsOn.Number == nil ||
		*card.WaitsOn.Agent != row.Agent || *card.WaitsOn.Number != row.Number ||
		len(card.Options) != 2 || len(card.Text) != 1 || card.Options[1].Key != nil || card.Text[0].Name != "why" {
		t.Fatalf("%+v", card)
	}
}

func TestErrors(t *testing.T) {
	for _, tc := range []struct {
		body string
		want error
	}{
		{`print('{"version":2,"threads":false}')`, ErrVersion},
		{`print('{"version":1} trailing')`, ErrMalformed},
		{`print('{"version":1}')`, ErrMalformed},
		{`print('{}')`, ErrMalformed},
		{`print('{"version":1,"threads":[],"agents":false}')`, ErrMalformed},
		{`sys.exit(7)`, ErrCommand},
	} {
		c := fixture(t, tc.body)
		_, err := c.Overview(context.Background())
		if !errors.Is(err, tc.want) {
			t.Errorf("%s: got %v, want %v", tc.body, err, tc.want)
		}
	}
	c := fixture(t, `print(open("testdata/card.json").read())`)
	if _, err := c.Card(context.Background(), Ref{"peer", "2"}); !errors.Is(err, ErrMalformed) {
		t.Fatal(err)
	}
}

func TestCancellation(t *testing.T) {
	c := fixture(t, "time.sleep(30)")
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := c.Overview(ctx); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	ctx, stop := context.WithTimeout(context.Background(), 100*time.Millisecond)
	defer stop()
	if _, err := c.Card(ctx, Ref{"peer", "1"}); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatal(err)
	}
}

func TestLiteralArguments(t *testing.T) {
	c := fixture(t, `assert sys.argv[1:] == ["card", "a; echo b", "$(echo 1)", "--json"]
sys.exit(2)`)
	_, err := c.Card(context.Background(), Ref{"a; echo b", "$(echo 1)"})
	var exit *exec.ExitError
	if !errors.Is(err, ErrCommand) || !errors.As(err, &exit) || exit.ExitCode() != 2 {
		t.Fatal(err)
	}
}

func TestObservedOverview(t *testing.T) {
	c := fixture(t, `assert sys.argv[1:] == ["overview","--observed","--json"]
print('{"version":1,"threads":[],"agents":[{"handle":"a","session_title":"label","terminal_title":"label","observed":"working"}]}')`)
	o, err := c.ObservedOverview(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	a := o.Agents[0]
	if a.Task != nil || *a.SessionTitle != "label" || *a.TerminalTitle != "label" || *a.Observed != "working" {
		t.Fatal(a)
	}
}

func TestExchange(t *testing.T) {
	c := fixture(t, `assert sys.argv[1:] == ["exchange","abc","--json"]
print('{"version":1,"key":"abc","count":1,"messages":[{"sequence":1,"text":"request"}]}')`)
	if x, err := c.Exchange(context.Background(), "abc"); err != nil || x.Messages[0].Text != "request" {
		t.Fatal(x, err)
	}
	for _, body := range []string{
		`{"version":1,"key":"other","count":1,"messages":[{"sequence":1}]}`,
		`{"version":1,"key":"abc","count":2,"messages":[{"sequence":1}]}`,
		`{"version":1,"key":"abc","count":1,"messages":[{"sequence":2}]}`,
	} {
		if _, err := fixture(t, "print('"+body+"')").Exchange(context.Background(), "abc"); !errors.Is(err, ErrMalformed) {
			t.Fatal(err)
		}
	}
}
