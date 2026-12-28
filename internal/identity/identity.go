// Package identity resolves local Git attribution. It never selects credentials.
package identity

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"unicode"

	"go.yaml.in/yaml/v3"
)

type Person struct {
	Name  string `json:"name"`
	Email string `json:"email"`
}

type Profile struct {
	Person    `yaml:",inline"`
	Author    *Person `yaml:"author,omitempty"`
	Committer *Person `yaml:"committer,omitempty"`
}

type Config struct {
	Identities map[string]Profile
	Workspaces map[string]string
}

type Selection struct {
	Ref       string `json:"ref"`
	Revision  string `json:"revision"`
	Origin    string `json:"origin"`
	Author    Person `json:"author"`
	Committer Person `json:"committer"`
}

var validRef = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$`)

func Load(path string) (Config, error) {
	var c Config
	f, err := os.Open(path)
	if err != nil {
		return c, err
	}
	defer f.Close()
	d := yaml.NewDecoder(f)
	d.KnownFields(true)
	if d.Decode(&c) != nil || d.Decode(new(any)) != io.EOF || c.Identities == nil {
		return Config{}, errors.New("expected one YAML document with identities and optional workspaces")
	}
	for ref, p := range c.Identities {
		if !validRef.MatchString(ref) {
			return Config{}, errors.New("invalid identity name")
		}
		if p.Author == nil {
			p.Author = &p.Person
		} else if p.Person != (Person{}) {
			return Config{}, fmt.Errorf("%s: choose either name/email or author", ref)
		}
		if p.Committer == nil {
			p.Committer = p.Author
		}
		if !p.Author.valid() || !p.Committer.valid() {
			return Config{}, fmt.Errorf("%s: need a valid Git name and email", ref)
		}
		c.Identities[ref] = p
	}
	roots := make(map[string]string)
	for root, ref := range c.Workspaces {
		if !filepath.IsAbs(root) {
			return Config{}, errors.New("workspace paths must be absolute")
		}
		if real, err := filepath.EvalSymlinks(root); err == nil {
			root = real
		}
		root = filepath.Clean(root)
		if _, ok := roots[root]; ok {
			return Config{}, fmt.Errorf("duplicate workspace %q", root)
		}
		if !validRef.MatchString(ref) {
			return Config{}, errors.New("invalid workspace identity name")
		}
		roots[root] = ref
	}
	c.Workspaces = roots
	return c, nil
}

func (p Person) valid() bool {
	return p.Name != "" && strings.TrimSpace(p.Name) == p.Name && strings.Count(p.Email, "@") == 1 &&
		!strings.HasPrefix(p.Email, "@") && !strings.HasSuffix(p.Email, "@") && strings.IndexFunc(p.Email, unicode.IsSpace) < 0 &&
		!strings.ContainsAny(p.Name+p.Email, "<>") && strings.IndexFunc(p.Name+p.Email, unicode.IsControl) < 0
}

// Resolve uses the most specific workspace root containing the canonical folder.
// A supplied reference (including an instance binding) always wins.
func (c Config) Resolve(folder, ref string) (Selection, error) {
	origin := "explicit"
	if ref == "" {
		var best string
		for root, name := range c.Workspaces {
			rel, err := filepath.Rel(root, folder)
			if err == nil && rel != ".." && !strings.HasPrefix(rel, "../") && len(root) > len(best) {
				best, ref = root, name
			}
		}
		if best == "" {
			return Selection{Origin: "inherited"}, nil
		}
		origin = "workspace:" + best
	}
	p, ok := c.Identities[ref]
	if !ok {
		return Selection{}, fmt.Errorf("identity %q is missing", ref)
	}
	data, _ := json.Marshal([]Person{*p.Author, *p.Committer})
	return Selection{Ref: ref, Origin: origin, Revision: fmt.Sprintf("%x", sha256.Sum256(data)), Author: *p.Author, Committer: *p.Committer}, nil
}
