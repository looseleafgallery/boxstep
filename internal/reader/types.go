package reader

// Times are Unix seconds with fractional precision. A nil Session means no writer.
type Overview struct {
	Consultations            []Consultation `json:"consultations,omitempty"`
	ConsultationsUnavailable bool           `json:"consultations_unavailable,omitempty"`
	Version                  int
	Pins                     int
	Threads                  []Thread
	Agents                   []Agent
}

type Agent struct {
	SessionTitle             *string `json:"session_title,omitempty"`
	TerminalTitle            *string `json:"terminal_title,omitempty"`
	Task, Observed           *string `json:",omitempty"`
	Handle                   string
	Role, Session, Workspace *string
	PinnedAt                 *float64 `json:"pinned_at"`
	Asked                    int
	AskedSince               *float64 `json:"asked_since"`
}

// Ref is scoped to an instance. Thread numbers are strings on the wire.
type Ref struct{ Agent, Number string }

type Thread struct {
	Ref
	Kind, Title, State string
	Since, Proposed    float64
	PinnedAt           *float64 `json:"pinned_at"`
	Pin, Session       *string
	Ready              bool
	Version            int   // proposal number, independent of the envelope version
	Rev                int   // event count, including context changes
	HoldsUp            []Ref `json:"holds_up"`
}

func (t Thread) knownState() bool {
	switch t.State {
	case "asked", "blocked", "ruled", "done", "dropped":
		return true
	}
	return false
}

func (t Thread) valid() bool {
	return t.Agent != "" && t.Number != "" && t.State != "" && t.Version > 0 && t.Rev > 0
}

type Card struct {
	Version int
	Thread  Thread
	Options []Option
	Text    []Field
	Context []ContextEntry
	Ruling  *Ruling
	Dropped *Drop
	WaitsOn *Dependency `json:"waits_on"`
	Outcome *string
}

type Option struct{ Key, Label *string }
type Field struct{ Name, Text string }
type ContextEntry struct {
	At   float64
	Text string
}
type Ruling struct {
	At                 float64
	Version            int
	Choice, Note, Said *string
}
type Drop struct {
	By           string
	Reason, Said *string
}
type Dependency struct {
	Text          string
	Agent, Number *string
}

// Consultation is a summary. Message bodies require a separate operator read.
type Consultation struct {
	Key, ID, Workspace, Requester, Recipient, State string
	Count                                           int
}
type Exchange struct {
	Version int
	Consultation
	Messages     []Message
	Thread       *string
	ThreadStatus *string `json:"thread_status"`
}
type Message struct {
	Sequence             int
	From, To, Kind, Text string
	Artifacts            []string
}
