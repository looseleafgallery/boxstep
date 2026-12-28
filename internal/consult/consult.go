// Package consult models one two-party exchange. Callers serialize Apply, persist
// successful changes and supply the instance authenticated by the current writer.
package consult

import (
	"errors"
	"regexp"
	"slices"
	"strings"
)

type Message struct {
	ID           string   `json:"id"`
	Kind         string   `json:"kind"`
	From         string   `json:"from"`
	To           string   `json:"to"`
	Text         string   `json:"text"`
	Artifacts    []string `json:"artifacts,omitempty"`
	Sequence     int      `json:"sequence"`
	Acknowledged bool     `json:"acknowledged"`
}

type Conversation struct {
	ID        string    `json:"id"`
	Requester string    `json:"requester"`
	Recipient string    `json:"recipient"`
	Thread    string    `json:"thread,omitempty"`
	Messages  []Message `json:"messages"`
}

type Action struct {
	Actor     string   `json:"actor"`
	Kind      string   `json:"kind"`
	ID        string   `json:"id"`
	To        string   `json:"to,omitempty"`
	Thread    string   `json:"thread,omitempty"`
	Text      string   `json:"text,omitempty"`
	Artifacts []string `json:"artifacts,omitempty"`
}

var key = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$`)
var reference = regexp.MustCompile(`^[1-9][0-9]*@[1-9][0-9]*$`)

// Apply opens a zero conversation with send. The first message ID is also
// the conversation ID. Message IDs are unique within that conversation.
func (c *Conversation) Apply(a Action) error {
	if a.Actor == "" || !key.MatchString(a.ID) {
		return errors.New("invalid actor or message ID")
	}
	if a.Kind == "send" {
		if a.To == "" || a.To == a.Actor || (a.Thread != "" && !reference.MatchString(a.Thread)) {
			return errors.New("invalid recipient or thread")
		}
		if c.ID != "" && (a.ID != c.ID || a.Actor != c.Requester || a.To != c.Recipient || a.Thread != c.Thread) {
			return errors.New("conflicting request")
		}
	} else if c.ID == "" || (a.Actor != c.Requester && a.Actor != c.Recipient) || a.To != "" || a.Thread != "" {
		return errors.New("unavailable consultation")
	}
	if a.Kind == "ack" {
		for i, m := range c.Messages {
			if m.ID == a.ID && m.To == a.Actor && a.Text == "" && len(a.Artifacts) == 0 {
				c.Messages[i].Acknowledged = true
				return nil
			}
		}
		return errors.New("not an incoming message")
	}
	if strings.TrimSpace(a.Text) == "" || len(a.Text) > 65536 {
		return errors.New("expected nonblank message up to 64 KiB")
	}
	if len(a.Artifacts) > 16 || (a.Kind != "complete" && len(a.Artifacts) > 0) {
		return errors.New("only a result may include up to 16 references")
	}
	for _, ref := range a.Artifacts {
		if strings.TrimSpace(ref) == "" || len(ref) > 1024 {
			return errors.New("invalid artifact reference")
		}
	}
	switch a.Kind {
	case "send", "reply":
	case "complete":
		if a.Actor != c.Recipient {
			return errors.New("only the recipient may complete")
		}
	case "cancel":
		if a.Actor != c.Requester {
			return errors.New("only the requester may cancel")
		}
	default:
		return errors.New("unknown action")
	}
	// Replay precedes the terminal guard so a lost result receipt is recoverable.
	for _, m := range c.Messages {
		if m.ID == a.ID {
			if m.From == a.Actor && m.Kind == a.Kind && m.Text == a.Text && slices.Equal(m.Artifacts, a.Artifacts) {
				return nil
			}
			return errors.New("conflicting message ID")
		}
	}
	if len(c.Messages) > 0 {
		last := c.Messages[len(c.Messages)-1].Kind
		if last == "cancel" || last == "complete" {
			return errors.New("consultation already closed")
		}
	}
	if a.Kind == "send" {
		c.ID, c.Requester, c.Recipient, c.Thread = a.ID, a.Actor, a.To, a.Thread
	}
	to := c.Recipient
	if a.Actor == to {
		to = c.Requester
	}
	c.Messages = append(c.Messages, Message{ID: a.ID, From: a.Actor, To: to, Kind: a.Kind, Text: a.Text, Artifacts: slices.Clone(a.Artifacts), Sequence: len(c.Messages) + 1})
	return nil
}
