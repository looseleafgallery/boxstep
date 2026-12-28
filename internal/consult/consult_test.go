package consult

import (
	"sync"
	"testing"
)

func TestExchange(t *testing.T) {
	var c Conversation
	send := Action{Actor: "one", To: "two", ID: "q", Kind: "send", Text: "Review?", Thread: "17@1"}
	reply := Action{Actor: "two", ID: "r", Kind: "reply", Text: "go 17"}
	result := Action{Actor: "two", ID: "done", Kind: "complete", Text: "Reviewed", Artifacts: []string{"note"}}
	for _, a := range []Action{send, send, reply, reply, {Actor: "one", Kind: "reply", ID: "r2", Text: "Details"}, result, result, send} {
		if err := c.Apply(a); err != nil {
			t.Fatal(err)
		}
	}
	for _, a := range []Action{
		{Actor: "two", Kind: "reply", ID: "r", Text: "Different"},
		{Actor: "two", Kind: "complete", ID: "done", Text: "Reviewed"},
		{Actor: "one", Kind: "cancel", ID: "late", Text: "Stop"},
		{Actor: "one", Kind: "ack", ID: "q"},
		{Actor: "third", Kind: "ack", ID: "q"},
	} {
		if c.Apply(a) == nil {
			t.Fatal(a)
		}
	}
	if len(c.Messages) != 4 || c.Messages[3].Sequence != 4 {
		t.Fatal(c)
	}
}

func TestOneTerminalTransition(t *testing.T) {
	var c Conversation
	if err := c.Apply(Action{Actor: "one", To: "two", Kind: "send", ID: "q", Text: "Review"}); err != nil {
		t.Fatal(err)
	}
	for _, a := range []Action{{Actor: "two", Kind: "cancel"}, {Actor: "one", Kind: "complete"}, {Actor: "third", Kind: "reply"}} {
		a.ID, a.Text = "bad", "bad"
		if c.Apply(a) == nil {
			t.Fatal(a)
		}
	}
	var guard sync.Mutex
	results := make(chan error, 2)
	for _, a := range []Action{{Actor: "one", Kind: "cancel"}, {Actor: "two", Kind: "complete"}} {
		go func(a Action) {
			guard.Lock()
			defer guard.Unlock()
			a.ID, a.Text = a.Kind, "finished"
			results <- c.Apply(a)
		}(a)
	}
	first, second := <-results, <-results
	if (first == nil) == (second == nil) || len(c.Messages) != 2 {
		t.Fatal(first, second)
	}
}
