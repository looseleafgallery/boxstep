// Internal helper invoked by boxstep. Only exec changes the child environment.
package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"sort"
	"syscall"

	"github.com/looseleafgallery/boxstep/internal/identity"
)

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run(args []string) error {
	bad := errors.New("use boxstep identity")
	if len(args) < 2 {
		return bad
	}
	cfg, err := identity.Load(args[1])
	if err != nil {
		return err
	}
	switch args[0] {
	case "list":
		names := make([]string, 0, len(cfg.Identities))
		for name := range cfg.Identities {
			names = append(names, name)
		}
		sort.Strings(names)
		return json.NewEncoder(os.Stdout).Encode(names)
	case "resolve":
		if len(args) != 4 {
			return bad
		}
		s, err := cfg.Resolve(args[2], args[3])
		if err != nil {
			return err
		}
		return json.NewEncoder(os.Stdout).Encode(s)
	case "exec":
		if len(args) < 5 || args[2] == "" {
			return bad
		}
		s, err := cfg.Resolve("", args[2])
		if err != nil {
			return err
		}
		if s.Revision != args[3] {
			return errors.New("identity changed since launch preview")
		}
		path, err := exec.LookPath(args[4])
		if err != nil {
			return err
		}
		for k, v := range map[string]string{
			"GIT_AUTHOR_NAME": s.Author.Name, "GIT_AUTHOR_EMAIL": s.Author.Email,
			"GIT_COMMITTER_NAME": s.Committer.Name, "GIT_COMMITTER_EMAIL": s.Committer.Email,
			"BOXSTEP_GIT_IDENTITY": s.Ref, "BOXSTEP_GIT_REVISION": s.Revision,
		} {
			if err := os.Setenv(k, v); err != nil {
				return err
			}
		}
		return syscall.Exec(path, args[4:], os.Environ())
	default:
		return bad
	}
}
