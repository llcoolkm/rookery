//go:build linux

package linux

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/llcoolkm/rookery/go/platform"
)

func TestLookPathFallsBackToUserBinDirs(t *testing.T) {
	for _, dir := range UserBinDirs {
		t.Run(dir, func(t *testing.T) {
			home := t.TempDir()
			t.Setenv("HOME", home)
			t.Setenv("PATH", t.TempDir())
			want := filepath.Join(home, dir, "claude")
			if err := os.MkdirAll(filepath.Dir(want), 0o755); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(want, []byte("#!/bin/sh\n"), 0o755); err != nil {
				t.Fatal(err)
			}
			got, err := lookPath("claude")
			if err != nil || got != want {
				t.Fatal(got, err)
			}
		})
	}
}

func TestLookPathPrefersPath(t *testing.T) {
	home, bin := t.TempDir(), t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("PATH", bin)
	for _, p := range []string{filepath.Join(bin, "claude"), filepath.Join(home, ".local/bin", "claude")} {
		os.MkdirAll(filepath.Dir(p), 0o755)
		if err := os.WriteFile(p, []byte("#!/bin/sh\n"), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	if got, err := lookPath("claude"); err != nil || got != filepath.Join(bin, "claude") {
		t.Fatal(got, err)
	}
}

func TestMissingExecutableIsReportedAsNotFound(t *testing.T) {
	t.Setenv("HOME", t.TempDir())
	t.Setenv("PATH", t.TempDir())
	_, err := ResolveExecutable("claude")
	if !errors.Is(err, platform.ErrExecutableNotFound) || !strings.Contains(err.Error(), "claude executable not found") ||
		!strings.Contains(err.Error(), "~/.local/bin") {
		t.Fatal(err)
	}
}
