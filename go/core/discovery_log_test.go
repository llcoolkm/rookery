package core

import (
	"bytes"
	"log"
	"os"
	"strings"
	"testing"
)

func TestDiscoveryChangesAreLoggedOnce(t *testing.T) {
	var out bytes.Buffer
	log.SetOutput(&out)
	t.Cleanup(func() { log.SetOutput(os.Stderr) })
	missing := map[string]string{"claude": "executable not found"}
	logDiscoveryChanges(nil, missing)
	logDiscoveryChanges(missing, missing)
	logDiscoveryChanges(missing, map[string]string{})
	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if len(lines) != 2 || !strings.Contains(lines[0], `provider discovery failed provider=claude error="executable not found"`) ||
		!strings.Contains(lines[1], "provider discovery recovered provider=claude") {
		t.Fatal(out.String())
	}
}
