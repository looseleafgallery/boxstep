package main

import (
	"context"
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/looseleafgallery/boxstep/internal/reader"
)

func fixture(t *testing.T) demo {
	var d demo
	if err := json.Unmarshal(sample, &d); err != nil {
		t.Fatal(err)
	}
	return d
}

type changed struct{ demo }

func (d changed) Card(ctx context.Context, ref reader.Ref) (reader.Card, error) {
	c, err := d.demo.Card(ctx, ref)
	c.Thread.Rev++
	return c, err
}

func TestSelection(t *testing.T) {
	ctx := context.Background()
	d := fixture(t)
	first, err := snapshot(ctx, d, reader.Ref{})
	if err != nil || first.Detail == nil || first.Ready != 2 || first.Pins != 2 {
		t.Fatal(first, err)
	}
	ref := first.Selected
	d.Threads[0], d.Threads[1] = d.Threads[1], d.Threads[0]
	d.Cards[0], d.Cards[1] = d.Cards[1], d.Cards[0]
	next, err := snapshot(ctx, d, ref)
	if err != nil || next.Detail == nil || next.Detail.Thread.Ref != ref {
		t.Fatal(next, err)
	}
	stale, _ := snapshot(ctx, changed{d}, ref)
	if stale.Detail != nil || stale.Warning == "" {
		t.Fatal(stale)
	}
	d.Threads[1].State = "done"
	d.Threads[1].Pin = nil
	gone, _ := snapshot(ctx, d, ref)
	if gone.Detail != nil || gone.Warning == "" {
		t.Fatal(gone)
	}
}

func TestReadOnly(t *testing.T) {
	d := fixture(t)
	d.Agents[0].Workspace = nil
	d.Threads[1].Title = "<script>bad()</script>"
	h := handler("local", "/key/", d)
	for _, tc := range []struct {
		method, url string
		status      int
	}{
		{"POST", "http://local/key/", 404}, {"GET", "http://other/key/", 404},
		{"GET", "http://local/", 404}, {"GET", "http://local/key/rule", 404},
		{"GET", "http://local/key/", 200},
	} {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest(tc.method, tc.url, nil))
		if w.Code != tc.status {
			t.Fatal(tc, w.Code)
		}
		if tc.status == 200 {
			body := w.Body.String()
			for _, expected := range []string{"atlas-studio", "Task</dt><dd>Unknown", "working", "No writer", "permission prompt", "trust prompts", "delta #3", "&lt;script&gt;"} {
				if !strings.Contains(body, expected) {
					t.Error(expected)
				}
			}
			if strings.Contains(body, "<script>bad") || strings.Contains(body, "&lt;nil&gt;") {
				t.Error("unsafe or missing field")
			}
		}
	}
}

func TestConsultationNavigation(t *testing.T) {
	d := fixture(t)
	d.Transcript[0].Text = "<script>bad()</script>"
	h := handler("local", "/key/", d)
	for _, tc := range []struct {
		url  string
		want []string
	}{
		{"", []string{"?exchange=demo&amp;from=atlas", "?exchange=demo&amp;from=delta"}},
		{"?exchange=demo&from=delta", []string{"#agent-delta", "notes/import-window.md", "&lt;script&gt;", "2 ready"}},
		{"?exchange=gone", []string{"Consultation unavailable"}},
	} {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest("GET", "http://local/key/"+tc.url, nil))
		for _, part := range tc.want {
			if !strings.Contains(w.Body.String(), part) {
				t.Error(tc.url, part)
			}
		}
	}
}
