// Package reader queries the Boxstep CLI. It does not need a terminal or a live session.
package reader

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os/exec"
	"slices"
)

var (
	ErrVersion   = errors.New("unsupported Boxstep JSON version")
	ErrMalformed = errors.New("malformed Boxstep response")
	ErrCommand   = errors.New("Boxstep command failed")
)

// Client runs the installed boxstep command unless Path names another executable.
type Client struct{ Path string }

func (c Client) Overview(ctx context.Context) (Overview, error) {
	return c.overview(ctx, "overview")
}

// ObservedOverview adds last reported surface facts without reconciling sessions.
func (c Client) ObservedOverview(ctx context.Context) (Overview, error) {
	return c.overview(ctx, "overview", "--observed")
}

func (c Client) overview(ctx context.Context, args ...string) (Overview, error) {
	var data Overview
	if err := c.query(ctx, &data, args...); err != nil {
		return Overview{}, err
	}
	if data.Pins < 0 || data.Threads == nil || data.Agents == nil {
		return Overview{}, ErrMalformed
	}
	// CARD.md asks readers to ignore rows with states introduced after this client.
	data.Threads = slices.DeleteFunc(data.Threads, func(t Thread) bool { return t.State != "" && !t.knownState() })
	for _, t := range data.Threads {
		if !t.valid() {
			return Overview{}, ErrMalformed
		}
	}
	for _, a := range data.Agents {
		if a.Handle == "" {
			return Overview{}, ErrMalformed
		}
	}
	return data, nil
}

func (c Client) Card(ctx context.Context, ref Ref) (Card, error) {
	var data Card
	if err := c.query(ctx, &data, "card", ref.Agent, ref.Number); err != nil {
		return Card{}, err
	}
	if !data.Thread.valid() || data.Thread.Ref != ref {
		return Card{}, fmt.Errorf("%w: invalid or mismatched thread", ErrMalformed)
	}
	return data, nil
}

func (c Client) query(ctx context.Context, dest any, args ...string) error {
	path := c.Path
	if path == "" {
		path = "boxstep"
	}
	out, err := exec.CommandContext(ctx, path, append(args, "--json")...).Output()
	if err != nil {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		return fmt.Errorf("%w: %s: %w", ErrCommand, args[0], err)
	}
	return decode(out, dest)
}

func decode(out []byte, dest any) error {
	// Check the envelope before assuming the body has the v1 shape.
	var header struct{ Version *int }
	if err := json.Unmarshal(out, &header); err != nil {
		return fmt.Errorf("%w: %w", ErrMalformed, err)
	}
	if header.Version == nil {
		return fmt.Errorf("%w: missing version", ErrMalformed)
	}
	if *header.Version != 1 {
		return fmt.Errorf("%w: %d", ErrVersion, *header.Version)
	}
	if err := json.Unmarshal(out, dest); err != nil {
		return fmt.Errorf("%w: %w", ErrMalformed, err)
	}
	return nil
}

// Exchange returns an ordered transcript without acknowledging any delivery.
func (c Client) Exchange(ctx context.Context, key string) (Exchange, error) {
	var x Exchange
	if err := c.query(ctx, &x, "exchange", key); err != nil {
		return Exchange{}, err
	}
	if x.Key != key || x.Count != len(x.Messages) || x.Count < 1 {
		return Exchange{}, ErrMalformed
	}
	for i, m := range x.Messages {
		if m.Sequence != i+1 {
			return Exchange{}, ErrMalformed
		}
	}
	return x, nil
}
