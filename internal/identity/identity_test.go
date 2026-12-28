package identity

import (
	"os"
	"path/filepath"
	"testing"
)

func configFile(t *testing.T, data string) string {
	t.Helper()
	p := filepath.Join(t.TempDir(), "identities.yaml")
	if err := os.WriteFile(p, []byte(data), 0600); err != nil {
		t.Fatal(err)
	}
	return p
}

func TestWorkspaceBoundaries(t *testing.T) {
	c, err := Load(configFile(t, `
identities:
  first: {name: One, email: one@example.org}
  second:
    author: {name: Two, email: two@example.org}
    committer: {name: Other, email: other@example.org}
workspaces:
  /projects: first
  /projects/a: second
`))
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct{ dir, ref, want string }{
		{"/projects/a/sub", "", "second"},
		{"/projects/abc", "", "first"},
		{"/projects-old", "", ""},
		{"/projects/a", "first", "first"},
	} {
		s, err := c.Resolve(tc.dir, tc.ref)
		if err != nil || s.Ref != tc.want {
			t.Errorf("%+v: got %+v, %v", tc, s, err)
		}
	}
	saved, _ := c.Resolve("", "second")
	if saved.Author.Name != "Two" || saved.Committer.Name != "Other" {
		t.Fatalf("%+v", saved)
	}
	first, _ := c.Resolve("", "first")
	if first.Author != first.Committer {
		t.Fatal("default committer differs")
	}
	c.Identities["second"].Committer.Email = "changed@example.org"
	changed, _ := c.Resolve("", "second")
	if saved.Revision == changed.Revision {
		t.Fatal("committer change did not move revision")
	}
}

func TestInvalidConfig(t *testing.T) {
	for _, data := range []string{
		`identities: {one: {name: A}}`,
		`identities: {one: {name: "A\nB", email: a@example.org}}`,
		`identities: {one: {name: A, email: a@example.org, token: ignored}}`,
		`identities: {one: {name: A, email: a@example.org, author: {name: A, email: a@example.org}}}`,
		`identities: {one: {}, one: {}}`,
		`identities: {}
workspaces: {relative: one}`,
		`identities: {}
---
identities: {}`,
	} {
		if _, err := Load(configFile(t, data)); err == nil {
			t.Errorf("accepted %q", data)
		}
	}
}
