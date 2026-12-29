// Command boxstep-desktop serves a private, read-only window on the local CLI.
package main

import (
	"context"
	"crypto/rand"
	_ "embed"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"html/template"
	"log"
	"net"
	"net/http"
	"strings"
	"time"

	"github.com/looseleafgallery/boxstep/internal/reader"
)

//go:embed demo.json
var sample []byte

//go:embed index.html
var html string

//go:embed refresh.js
var script string

//go:embed style.css
var css string

type source interface {
	Exchange(context.Context, string) (reader.Exchange, error)
	ObservedOverview(context.Context) (reader.Overview, error)
	Card(context.Context, reader.Ref) (reader.Card, error)
}
type demo struct {
	reader.Overview
	Cards      []reader.Card
	Transcript []reader.Message
}

func (d demo) ObservedOverview(context.Context) (reader.Overview, error) { return d.Overview, nil }
func (d demo) Card(_ context.Context, r reader.Ref) (reader.Card, error) {
	for i, t := range d.Threads {
		if t.Ref == r && i < len(d.Cards) {
			c := d.Cards[i]
			c.Thread = t
			return c, nil
		}
	}
	return reader.Card{}, reader.ErrMalformed
}

func (d demo) Exchange(_ context.Context, key string) (reader.Exchange, error) {
	for _, item := range d.Consultations {
		if item.Key == key {
			return reader.Exchange{Version: 1, Consultation: item, Messages: d.Transcript}, nil
		}
	}
	return reader.Exchange{}, reader.ErrMalformed
}

type view struct {
	Exchange *reader.Exchange
	Back     string
	reader.Overview
	Selected reader.Ref
	Detail   *reader.Card
	Warning  string
	Ready    int
	Demo     bool
}

func snapshot(ctx context.Context, s source, selected reader.Ref) (view, error) {
	return project(ctx, s, selected, "", "")
}

func project(ctx context.Context, s source, selected reader.Ref, key, back string) (view, error) {
	o, err := s.ObservedOverview(ctx)
	if err != nil {
		return view{}, err
	}
	_, fixture := s.(demo)
	v := view{Overview: o, Selected: selected, Demo: fixture}
	v.Threads = nil
	for _, t := range o.Threads {
		if (t.State == "done" || t.State == "dropped") && t.Pin == nil {
			continue
		}
		v.Threads = append(v.Threads, t)
		if t.Ready {
			v.Ready++
		}
	}
	if key != "" {
		v.Selected = reader.Ref{}
		v.Warning = "Consultation unavailable or changed. Refresh to retry."
		for _, row := range o.Consultations {
			if row.Key != key {
				continue
			}
			x, err := s.Exchange(ctx, key)
			if err == nil && x.Consultation == row {
				v.Warning = ""
				v.Exchange = &x
				v.Back = row.Requester
				if back == row.Recipient {
					v.Back = back
				}
			}
			break
		}
		return v, nil
	}
	if v.Selected == (reader.Ref{}) && len(v.Threads) > 0 {
		v.Selected = v.Threads[0].Ref
	}
	for _, t := range v.Threads {
		if t.Ref != v.Selected {
			continue
		}
		c, err := s.Card(ctx, t.Ref)
		if err != nil || c.Thread.Ref != t.Ref || c.Thread.Rev != t.Rev || c.Thread.Version != t.Version || c.Thread.State != t.State {
			v.Warning = "Card unavailable or changed during refresh. Refresh to retry."
		} else {
			v.Detail = &c
		}
		return v, nil
	}
	if v.Selected != (reader.Ref{}) {
		v.Warning = "This thread left the list. Select another question."
	}
	return v, nil
}

var page = template.Must(template.New("desktop").Funcs(template.FuncMap{
	"value": func(s *string) string {
		if s == nil || strings.TrimSpace(*s) == "" {
			return "Unknown"
		}
		return *s
	},
}).Parse(html))

func handler(host, path string, s source) http.Handler {
	slots := make(chan struct{}, 2)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := w.Header()
		h.Set("Cache-Control", "no-store")
		h.Set("Referrer-Policy", "no-referrer")
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
		if r.Host != host || !strings.HasPrefix(r.URL.Path, path) || r.Method != "GET" {
			http.NotFound(w, r)
			return
		}
		switch strings.TrimPrefix(r.URL.Path, path) {
		case "style.css":
			h.Set("Content-Type", "text/css")
			fmt.Fprint(w, css)
			return
		case "refresh.js":
			h.Set("Content-Type", "text/javascript")
			fmt.Fprint(w, script)
			return
		case "":
		default:
			http.NotFound(w, r)
			return
		}
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			http.Error(w, "Busy. Refresh to retry.", 503)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 6*time.Second)
		defer cancel()
		q := r.URL.Query()
		v, err := project(ctx, s, reader.Ref{Agent: q.Get("agent"), Number: q.Get("number")}, q.Get("exchange"), q.Get("from"))
		if err != nil {
			msg := "Overview unavailable. Check the installed boxstep CLI and refresh."
			if errors.Is(err, context.DeadlineExceeded) {
				msg = "Overview timed out. Refresh to retry."
			}
			http.Error(w, msg, 503)
			return
		}
		h.Set("Content-Type", "text/html; charset=utf-8")
		if err := page.Execute(w, v); err != nil {
			log.Print(err)
		}
	})
}

func main() {
	live := flag.Bool("live", false, "read installed boxstep instead of demo data")
	flag.Parse()
	var s source = reader.Client{}
	if !*live {
		var d demo
		if err := json.Unmarshal(sample, &d); err != nil {
			log.Fatal(err)
		}
		s = d
	}
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		log.Fatal(err)
	}
	secret := make([]byte, 24)
	if _, err := rand.Read(secret); err != nil {
		log.Fatal(err)
	}
	path := fmt.Sprintf("/%x/", secret)
	host := ln.Addr().String()
	fmt.Printf("http://%s%s\n", host, path)
	server := http.Server{Handler: handler(host, path, s), ReadTimeout: 4 * time.Second, WriteTimeout: 10 * time.Second, IdleTimeout: 30 * time.Second}
	log.Fatal(server.Serve(ln))
}
