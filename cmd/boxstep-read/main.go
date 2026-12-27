// Command boxstep-read exercises the reader without attaching to the terminal host.
package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"time"

	"github.com/looseleafgallery/boxstep/internal/reader"
)

func main() {
	path := flag.String("cli", "boxstep", "path to the Boxstep executable")
	flag.Parse()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	err := run(ctx, reader.Client{Path: *path}, flag.Args())
	cancel()
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run(ctx context.Context, c reader.Client, args []string) error {
	switch len(args) {
	case 0:
		o, err := c.Overview(ctx)
		if err != nil {
			return err
		}
		fmt.Printf("agents=%d threads=%d pins=%d\n", len(o.Agents), len(o.Threads), o.Pins)
		for _, t := range o.Threads {
			show(t)
		}
	case 2:
		card, err := c.Card(ctx, reader.Ref{Agent: args[0], Number: args[1]})
		if err != nil {
			return err
		}
		show(card.Thread)
		if d := card.WaitsOn; d != nil {
			fmt.Printf("waits on %q\n", d.Text)
		}
		for _, f := range card.Text {
			fmt.Printf("%q: %q\n", f.Name, f.Text)
		}
	default:
		return fmt.Errorf("usage: boxstep-read [-cli path] [handle number]")
	}
	return nil
}

func show(t reader.Thread) {
	fmt.Printf("%q#%q v%d rev%d %q live=%t pinned=%t holds=%d %q\n", t.Agent, t.Number, t.Version, t.Rev, t.State, t.Session != nil, t.Pin != nil, len(t.HoldsUp), t.Title)
}
