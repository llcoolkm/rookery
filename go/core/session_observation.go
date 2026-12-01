package core

import (
	"context"
	"encoding/json"
	"runtime"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/llcoolkm/rookery/go/platform"
)

func (h *Helper) tmuxPanes(ctx context.Context, discovered []Session) map[int]string {
	if tmux, ok := h.Process.(platform.TmuxPanes); ok {
		for _, session := range discovered {
			if sessionPaneProcess(session) != nil {
				return tmux.TmuxPanes(ctx)
			}
		}
	}
	return nil
}

func sessionPaneProcess(session Session) *platform.ProcessRef {
	// Codex's discovered PID pins the shared app server. It does not identify
	// the thread's UI process, so its ancestor chain cannot locate the thread.
	if session.Provider == "codex" {
		return nil
	}
	return session.ProcessRef
}

func (h *Helper) sessionTmux(ctx context.Context, ref *platform.ProcessRef, panes map[int]string) string {
	if ref == nil || len(panes) == 0 {
		return ""
	}
	ancestors, err := h.Process.Ancestors(ctx, *ref)
	if err != nil {
		return ""
	}
	for _, process := range ancestors {
		if coordinate := panes[process.PID]; platform.ValidTmuxCoordinate(coordinate) {
			return coordinate
		}
	}
	return ""
}

func sessionText(value string, maxBytes int) string {
	if len(value) > maxBytes || strings.TrimSpace(value) == "" || !utf8.ValidString(value) || strings.ContainsFunc(value, func(r rune) bool {
		return r < 32 || r >= 127 && r <= 159
	}) {
		return ""
	}
	return value
}

type heartbeatClocks struct {
	wall           time.Time
	awake, elapsed time.Duration
}

type sleepInterval struct {
	startElapsed, wakeElapsed, awakeAtWake time.Duration
}

func (h *Helper) observeClocks(wall time.Time) (sleptSeconds, awakeSeconds float64) {
	clock, ok := h.Process.(interface {
		SleepClocks() (time.Duration, time.Duration, bool)
	})
	if !ok {
		return 0, 0
	}
	awake, elapsed, ok := clock.SleepClocks()
	previous := h.previousClocks
	if !ok {
		h.previousClocks = heartbeatClocks{}
		return 0, 0
	}
	// Strip Go's embedded monotonic reading before comparing wall times.
	wall = wall.Round(0)
	h.previousClocks = heartbeatClocks{wall, awake, elapsed}
	if !previous.wall.IsZero() {
		asleep := min(wall.Sub(previous.wall), elapsed-previous.elapsed) - (awake - previous.awake)
		if asleep > 30*time.Second {
			// Retain the earliest start across any brief, disconnected wakes.
			start := elapsed - asleep
			if h.pendingSleep != nil {
				start = h.pendingSleep.startElapsed
			}
			h.pendingSleep = &sleepInterval{startElapsed: start, wakeElapsed: elapsed, awakeAtWake: awake}
		}
	}
	if pending := h.pendingSleep; pending != nil {
		return (pending.wakeElapsed - pending.startElapsed).Seconds(), (awake - pending.awakeAtWake).Seconds()
	}
	return 0, 0
}

// Drop optional fields only when their exact HTTP encoding would push an
// otherwise working publication over the request size limit.
func sessionPublishRequest(rows []map[string]any, errs map[string]string, sleptSeconds, awakeSeconds float64) (RPCRequest, error) {
	payload := map[string]any{"sessions": rows, "errors": errs, "helper_version": Version, "platform": runtime.GOOS}
	if sleptSeconds > 0 {
		payload["slept_seconds"] = sleptSeconds
		payload["awake_seconds_since_wake"] = awakeSeconds
	}
	optional := [...]string{"cwd", "tmux", "waiting_for"}
	for i := 0; ; i++ {
		data, err := json.Marshal(payload)
		if err != nil {
			return RPCRequest{}, err
		}
		request := RPCRequest{Op: "publish", Data: data}
		body, err := json.Marshal(request)
		if err != nil {
			return RPCRequest{}, err
		}
		if len(body) <= maxRequestBytes || i == len(optional) {
			return request, nil
		}
		for _, row := range rows {
			delete(row, optional[i])
		}
	}
}
