//go:build linux || windows

package main

import (
	"context"
	"errors"
	"testing"

	"github.com/llcoolkm/rookery/go/core"
	"github.com/llcoolkm/rookery/go/provider"
	"github.com/llcoolkm/rookery/go/provider/codex"
)

func TestCodexMCPBindingChecksSourceBeforeSend(t *testing.T) {
	const child = "00000000-0000-4000-8000-000000000001"
	const parent = "00000000-0000-4000-8000-000000000002"
	for _, tc := range []struct {
		name, actor, metadata string
		dynamic               bool
		want                  string
	}{
		{"dynamic child", "", child, true, codex.ErrSubagent.Error()},
		{"explicit child", "node/codex:" + child, "", false, codex.ErrSubagent.Error()},
		{"inherited parent", "codex:" + parent, child, false, codex.ErrSubagent.Error()},
		{"inherited non-Codex binding", "claude:" + parent, child, false, codex.ErrSubagent.Error()},
		{"explicit binding mismatch", "codex:" + child, parent, false, "Codex caller does not match the explicitly bound session."},
		{"unverifiable actor", "codex:00000000-0000-4000-8000-000000000009", "", false, codex.ErrUnverified.Error()},
		{"top-level", "codex:" + parent, "", false, ""},
		{"dynamic top-level", "", parent, true, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			client := &core.Client{Actor: tc.actor, Config: core.Config{Node: "node"}}
			var p provider.Provider
			if tc.dynamic {
				p = &codex.Adapter{}
			}
			check := func(ctx context.Context, id string) error {
				switch id {
				case child:
					return codex.ErrSubagent
				case parent:
					return nil
				default:
					return codex.ErrUnverified
				}
			}
			params := map[string]any{"name": "send", "arguments": map[string]any{"to": "someone", "body": "hello"}}
			if tc.metadata != "" {
				params["_meta"] = map[string]any{"threadId": tc.metadata}
			}
			resolver := bindMCPClient(client, p, check)
			backend, err := resolver(context.Background(), params)
			if tc.want == "" {
				if err != nil || backend == nil {
					t.Fatalf("top-level denied: %v", err)
				}
				return
			}
			var invalid core.InvalidParams
			var operation core.OperationError
			if backend != nil || (!errors.As(err, &operation) && !errors.As(err, &invalid)) || err.Error() != tc.want {
				t.Fatalf("got backend %v and error %v; want %s", backend, err, tc.want)
			}
		})
	}
}
