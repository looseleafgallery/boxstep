// Internal transition helper. The CLI owns authentication, locking and storage.
package main

import (
	"encoding/json"
	"fmt"
	"os"

	"github.com/looseleafgallery/boxstep/internal/consult"
)

func main() {
	var input struct {
		Conversation consult.Conversation `json:"conversation"`
		Action       consult.Action       `json:"action"`
	}
	decoder := json.NewDecoder(os.Stdin)
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&input); err != nil {
		fmt.Fprintln(os.Stderr, "invalid consultation data")
		os.Exit(1)
	}
	if err := input.Conversation.Apply(input.Action); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	if err := json.NewEncoder(os.Stdout).Encode(input.Conversation); err != nil {
		os.Exit(1)
	}
}
