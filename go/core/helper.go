package core

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"maps"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/llcoolkm/rookery/go/platform"
)

type NativeHooks struct {
	Discover func(context.Context) ([]Session, map[string]string)
	Ready    func(Session) bool
	Submit   func(context.Context, Session, Message) (DeliveryResult, error)
}
type Helper struct {
	Process          platform.Process
	Service          platform.Service
	Store            *LocalStore
	Hub              HubClient
	Node             string
	Native           NativeHooks
	Sessions         []Session
	ProviderErrors   map[string]string
	syncMu           sync.Mutex
	lastSync         float64
	syncErr          error
	syncRunning      bool
	directoryVersion uint64
	directoryLoaded  uint64
	directoryReady   bool
	nextDiscovery    time.Time
	previousClocks   heartbeatClocks
	pendingSleep     *sleepInterval
	BusyDelivery     []string
	// AutoEnroll reports the node's auto-enroll setting; it is read on every
	// discovery, so switching it needs no restart. Nil means off.
	AutoEnroll func(context.Context) bool
}

func (h *Helper) Sync(ctx context.Context, wait float64) error {
	cursor, e := h.Store.Cursor(ctx)
	if e != nil {
		return e
	}
	var r struct {
		Events []Event
		Cursor int64
		Reset  bool `json:"reset_required"`
	}
	if e = RPC(ctx, h.Hub, "sync", map[string]any{"cursor": cursor, "limit": 128, "wait": wait}, &r); e != nil {
		return e
	}
	if r.Reset {
		if e = h.Bootstrap(ctx); e != nil {
			return e
		}
	} else if e = h.Store.Apply(ctx, r.Events, r.Cursor); e != nil {
		return e
	}
	h.syncMu.Lock()
	h.lastSync = seconds()
	h.syncErr = nil
	for _, event := range r.Events {
		if event.Type == "directory" {
			h.directoryVersion++
		}
	}
	if r.Reset {
		h.directoryVersion++
	}
	h.syncMu.Unlock()
	return nil
}
func (h *Helper) Bootstrap(ctx context.Context) error {
	data := map[string]any{"limit": 128}
	old, e := h.Store.Cursor(ctx)
	if e != nil {
		return e
	}
	var highWater *int64
	var previousAfter int64
	for {
		var r struct {
			Messages []Message
			Cursor   int64
			Next     *int64 `json:"next_after"`
		}
		if e = RPC(ctx, h.Hub, "bootstrap", data, &r); e != nil {
			return e
		}
		if highWater == nil {
			value := r.Cursor
			highWater = &value
		} else if r.Cursor != *highWater {
			return errors.New("invalid hub bootstrap cursor")
		}
		if r.Next != nil && *r.Next <= previousAfter {
			return errors.New("invalid hub bootstrap pagination")
		}
		events := []Event{}
		for _, m := range r.Messages {
			b, _ := json.Marshal(m)
			events = append(events, Event{Type: "message", Data: b})
		}
		cursor := old
		if r.Next == nil {
			cursor = *highWater
		}
		if e = h.Store.Apply(ctx, events, cursor); e != nil {
			return e
		}
		if r.Next == nil {
			return nil
		}
		data["after"] = *r.Next
		data["cursor"] = *highWater
		previousAfter = *r.Next
	}
}
func (h *Helper) dirtyDirectory() {
	h.syncMu.Lock()
	h.directoryVersion++
	h.syncMu.Unlock()
}

func (h *Helper) Requests(ctx context.Context) error {
	commands, e := h.Store.Commands(ctx, 64)
	if e != nil {
		return e
	}
	for _, c := range commands {
		r, e := h.Hub.Call(ctx, RPCRequest{Op: c.Op, Data: c.Data})
		if e != nil {
			if !Definite(e) {
				return e
			}
			if e = h.Store.Complete(ctx, c.ID, RPCResponse{OK: false, Error: e.Error()}); e != nil {
				return e
			}
		} else if e = h.Store.Complete(ctx, c.ID, RPCResponse{OK: true, Result: r}); e != nil {
			return e
		} else if c.Op == "enroll" || c.Op == "disable" || c.Op == "clear-alias" {
			h.dirtyDirectory()
		}
	}
	return nil
}
func (h *Helper) Report(ctx context.Context) error {
	attempts, e := h.Store.Reports(ctx)
	if e != nil {
		return e
	}
	for _, a := range attempts {
		r := SafeResult(a.Result)
		if e = RPC(ctx, h.Hub, "result", map[string]any{"message_id": a.MessageID, "claim_id": a.ClaimID, "status": r.Status, "detail": r.Detail, "_request_id": a.RequestID}, nil); e != nil {
			if !Definite(e) {
				return e
			}
			if e = h.Store.ReportRejected(ctx, a.ClaimID); e != nil {
				return e
			}
		} else if e = h.Store.MarkReported(ctx, a.ClaimID); e != nil {
			return e
		}
	}
	return nil
}
func (h *Helper) Publish(ctx context.Context) error {
	h.observeClocks(time.Now())
	sessions := []Session{}
	errs := map[string]string{}
	if h.Native.Discover != nil {
		sessions, errs = h.Native.Discover(ctx)
	}
	logDiscoveryChanges(h.ProviderErrors, errs)
	h.Sessions, h.ProviderErrors = sessions, maps.Clone(errs)
	if len(sessions) > 128 {
		return errors.New("provider discovery exceeds publish limit")
	}
	panes := h.tmuxPanes(ctx, sessions)
	rows := []map[string]any{}
	for _, s := range sessions {
		row := map[string]any{"provider": s.Provider, "id": s.ID, "name": s.Name, "status": s.Status, "admission": s.Admission}
		if s.PID > 0 {
			row["pid"] = s.PID
		}
		if s.Delivery != "" {
			row["delivery"] = s.Delivery
		}
		if waitingFor := sessionText(s.WaitingFor, 128); s.Status == "waiting" && waitingFor != "" {
			row["waiting_for"] = waitingFor
		}
		if tmux := h.sessionTmux(ctx, sessionPaneProcess(s), panes); tmux != "" {
			row["tmux"] = tmux
		}
		if cwd := sessionText(s.Cwd, 512); cwd != "" {
			row["cwd"] = cwd
		}
		rows = append(rows, row)
	}
	slept, awake := h.observeClocks(time.Now()) // Include awake time spent in discovery.
	request, e := sessionPublishRequest(rows, errs, slept, awake)
	if e != nil {
		return e
	}
	result, e := h.Hub.Call(ctx, request)
	if e != nil {
		return e
	}
	var published struct {
		InvalidMetadata int `json:"invalid_metadata"`
	}
	if e := json.Unmarshal(result, &published); e != nil {
		return errors.New("invalid hub publish response")
	}
	h.pendingSleep = nil
	if published.InvalidMetadata > 0 {
		if h.ProviderErrors == nil {
			h.ProviderErrors = map[string]string{}
		}
		h.ProviderErrors["hub_metadata"] = fmt.Sprintf("%d optional session fields rejected by hub", published.InvalidMetadata)
	}
	h.nextDiscovery = time.Now().Add(15 * time.Second)
	h.dirtyDirectory()
	return h.autoEnroll(ctx)
}

// autoEnroll enrolls every discovered session when the node asks for it. A
// session the operator disabled stays disabled; the hub re-pins a resumed
// session on publish, so enrolled sessions need nothing here.
func (h *Helper) autoEnroll(ctx context.Context) error {
	if h.AutoEnroll == nil || len(h.Sessions) == 0 || !h.AutoEnroll(ctx) {
		return nil
	}
	var directory struct {
		Sessions []struct {
			Key      string `json:"key"`
			Enrolled bool   `json:"enrolled"`
			Disabled bool   `json:"disabled"`
		} `json:"sessions"`
	}
	if e := RPC(ctx, h.Hub, "list", map[string]any{}, &directory); e != nil {
		return e
	}
	rows := map[string]int{}
	for i, s := range directory.Sessions {
		rows[s.Key] = i
	}
	failed := 0
	for _, s := range h.Sessions {
		key := h.Node + "/" + s.Provider + ":" + s.ID
		i, ok := rows[key]
		if !ok || directory.Sessions[i].Enrolled || directory.Sessions[i].Disabled {
			continue
		}
		if e := RPC(ctx, h.Hub, "enroll", map[string]any{"target": key}, nil); e != nil {
			failed++
		}
	}
	if h.ProviderErrors == nil {
		h.ProviderErrors = map[string]string{}
	}
	delete(h.ProviderErrors, "auto_enroll")
	if failed > 0 {
		h.ProviderErrors["auto_enroll"] = fmt.Sprintf("%d session(s) could not be enrolled; retried at next discovery", failed)
	}
	return nil
}
func (h *Helper) Deliver(ctx context.Context) error {
	messages, e := h.Store.PendingMessages(ctx, h.Node, 100)
	if e != nil {
		return e
	}
	for _, m := range messages {
		if m.Status != Pending || m.Expires <= seconds() || !strings.HasPrefix(m.Recipient, h.Node+"/") {
			continue
		}
		eligible, e := h.Store.DeliveryEligible(ctx, m.ID)
		if e != nil {
			return e
		}
		if !eligible {
			continue
		}
		reads, e := h.Store.PendingReads(ctx)
		if e != nil {
			return e
		}
		skip := false
		for _, id := range reads[m.Recipient] {
			if id == m.ID {
				skip = true
			}
		}
		if skip {
			continue
		}
		if m.ReceivedByHost == nil || !*m.ReceivedByHost {
			if e = RPC(ctx, h.Hub, "received", map[string]any{"message_id": m.ID}, nil); e != nil {
				return e
			}
		}
		var target *Session
		for i := range h.Sessions {
			s := &h.Sessions[i]
			if h.Node+"/"+s.Provider+":"+s.ID == m.Recipient {
				target = s
				break
			}
		}
		if target == nil || h.Native.Ready == nil || !h.Native.Ready(*target) {
			continue
		}
		var claim struct {
			Delivery *struct {
				Message Message
				Session Session
				ClaimID string `json:"claim_id"`
			}
		}
		if e = RPC(ctx, h.Hub, "claim", map[string]any{"message_id": m.ID}, &claim); e != nil {
			return e
		}
		if claim.Delivery == nil {
			continue
		}
		d := claim.Delivery
		if e = h.Store.StartAttempt(ctx, m.ID, d.ClaimID); e != nil {
			return e
		}
		result := DeliveryResult{Status: "held", LocalReason: "not_ready"}
		fresh := []Session{}
		if h.Native.Discover != nil {
			fresh, _ = h.Native.Discover(ctx)
		}
		var live *Session
		for i := range fresh {
			s := &fresh[i]
			if s.ID == target.ID && s.Provider == target.Provider {
				live = s
				break
			}
		}
		latestReads, e := h.Store.PendingReads(ctx)
		if e != nil {
			return e
		}
		pendingRead := false
		for _, id := range latestReads[m.Recipient] {
			if id == m.ID {
				pendingRead = true
			}
		}
		exactClaim := d.Message.ID == m.ID && d.Message.Recipient == m.Recipient && d.Session.ID == target.ID && d.Session.Provider == target.Provider
		pinnedSame := live != nil && target.ProcessRef != nil && live.ProcessRef != nil && *target.ProcessRef == *live.ProcessRef
		switch {
		case pendingRead:
			result.LocalReason = "pending_read"
		case !exactClaim:
			result.LocalReason = "claim_mismatch"
		case !pinnedSame || live.PID != target.PID || live.PID != d.Session.PID:
			result.LocalReason = "pin_mismatch"
		case !h.Native.Ready(*live):
			result.LocalReason = "not_idle"
		case d.Message.Expires <= seconds():
			result.LocalReason = "expired"
		}
		if !pendingRead && exactClaim && pinnedSame && live.PID == target.PID && live.PID == d.Session.PID && h.Native.Ready(*live) && d.Message.Expires > seconds() && h.Native.Submit != nil {
			result, e = h.Native.Submit(ctx, *live, d.Message)
			if e != nil {
				result = DeliveryResult{Status: "uncertain"}
			}
		}
		if result.Status == "held" {
			logHeld(result.LocalReason)
		}
		if e = h.Store.FinishAttempt(ctx, d.ClaimID, result); e != nil {
			return e
		}
		if live == nil {
			for i := range h.Sessions {
				if &h.Sessions[i] == target {
					h.Sessions = append(h.Sessions[:i], h.Sessions[i+1:]...)
					break
				}
			}
		} else {
			*target = *live
			if result.Status != "held" {
				target.Status = "busy"
			}
		}
		if result.Status == "held" {
			h.nextDiscovery = time.Time{}
		}
		if e = h.Report(ctx); e != nil {
			return e
		}
	}
	return nil
}
func (h *Helper) Cycle(ctx context.Context) error {
	if e := h.Report(ctx); e != nil {
		return e
	}
	if time.Now().After(h.nextDiscovery) {
		if e := h.Publish(ctx); e != nil {
			return e
		}
	}
	if e := h.Requests(ctx); e != nil {
		return e
	}
	h.syncMu.Lock()
	background := h.syncRunning
	h.syncMu.Unlock()
	if !background {
		if e := h.Sync(ctx, 0); e != nil {
			return e
		}
	}
	h.syncMu.Lock()
	version := h.directoryVersion
	dirty := !h.directoryReady || version != h.directoryLoaded
	h.syncMu.Unlock()
	if dirty {
		var directory map[string]any
		if e := RPC(ctx, h.Hub, "list", map[string]any{}, &directory); e != nil {
			return e
		}
		directory["updated"] = seconds()
		if e := h.Store.Put(ctx, "directory", directory); e != nil {
			return e
		}
		h.syncMu.Lock()
		h.directoryLoaded, h.directoryReady = version, true
		h.syncMu.Unlock()
	}
	return h.Deliver(ctx)
}
func (h *Helper) Health(ctx context.Context, running bool, cycleErr error) error {
	pid := 0
	if h.Process != nil {
		if ref, e := h.Process.Current(ctx); e == nil {
			pid = ref.PID
		}
	}
	var detail any
	if cycleErr != nil {
		detail = "helper cycle unavailable; requests remain queued"
	}
	h.syncMu.Lock()
	lastSync, syncErr := h.lastSync, h.syncErr
	h.syncMu.Unlock()
	if syncErr != nil {
		detail = "helper sync unavailable; requests remain queued"
	}
	var unknown *UnknownNodeError
	if errors.As(cycleErr, &unknown) || errors.As(syncErr, &unknown) {
		detail = (&UnknownNodeError{Node: h.Node}).Error()
	}
	return h.Store.Put(ctx, "health", map[string]any{"pid": pid, "running": running, "connected": running && cycleErr == nil && syncErr == nil && seconds()-lastSync < 40, "updated": seconds(), "node": h.Node, "error": detail, "provider_errors": h.ProviderErrors, "busy_delivery": h.BusyDelivery})
}
func (h *Helper) Run(ctx context.Context, once bool) error {
	lock, e := h.Store.Files.AdvisoryLock(ctx, h.Store.Root, "daemon.lock", false)
	if e != nil {
		return errors.New("a Rookery helper already owns this state directory")
	}
	defer lock.Close()
	if e = h.Store.RecoverAttempts(ctx); e != nil {
		return e
	}
	defer func() { _ = h.Health(context.Background(), false, e) }()
	if once {
		e = h.Cycle(ctx)
		_ = h.Health(ctx, false, e)
		return e
	}
	if managed, ok := h.Service.(interface {
		DaemonContext(context.Context) (context.Context, context.CancelFunc, error)
	}); ok {
		managedCtx, closeWatcher, err := managed.DaemonContext(ctx)
		if err != nil {
			log.Print("scheduled task stop listener unavailable; helper will continue with signal handling")
		} else {
			ctx = managedCtx
			defer closeWatcher()
		}
	}
	syncCtx, stopSync := context.WithCancel(ctx)
	h.syncMu.Lock()
	h.syncRunning = true
	h.syncMu.Unlock()
	syncDone := make(chan struct{})
	go func() {
		defer close(syncDone)
		delay := time.Second
		for syncCtx.Err() == nil {
			if err := h.Sync(syncCtx, 10); err != nil {
				h.syncMu.Lock()
				h.syncErr = err
				h.syncMu.Unlock()
				select {
				case <-syncCtx.Done():
					return
				case <-time.After(delay):
				}
				delay = min(30*time.Second, delay*2)
			} else {
				delay = time.Second
			}
		}
	}()
	defer func() {
		stopSync()
		<-syncDone
		h.syncMu.Lock()
		h.syncRunning = false
		h.syncMu.Unlock()
	}()
	pruneAt := time.Time{}
	healthAt := time.Time{}
	delay := 250 * time.Millisecond
	for {
		e = h.Cycle(ctx)
		if time.Now().After(healthAt) || e != nil {
			_ = h.Health(ctx, true, e)
			healthAt = time.Now().Add(10 * time.Second)
		}
		if time.Now().After(pruneAt) {
			_ = h.Store.Prune(ctx, time.Now())
			pruneAt = time.Now().Add(time.Hour)
		}
		if e != nil {
			delay = min(30*time.Second, max(time.Second, delay*2))
		} else {
			delay = 250 * time.Millisecond
		}
		select {
		case <-ctx.Done():
			shutdown, cancel := context.WithTimeout(context.Background(), 2*time.Second)
			_ = RPC(shutdown, h.Hub, "goodbye", map[string]any{}, nil)
			cancel()
			return nil
		case <-time.After(delay):
		}
	}
}

// logHeld accepts only fixed codes; provider errors and session metadata never
// enter local logs. The wire result is independently sanitized by SafeResult.
func logHeld(reason string) {
	switch reason {
	case "record_unsafe", "record_invalid", "endpoint_unsafe", "pin_mismatch", "not_idle", "polling", "expired", "pending_read", "claim_mismatch", "not_ready":
	default:
		reason = "not_ready"
	}
	log.Printf("native delivery held reason=%s", reason)
}

// logDiscoveryChanges puts provider discovery failures in the service log;
// otherwise they reach only health and the hub.
func logDiscoveryChanges(previous, current map[string]string) {
	names := map[string]bool{}
	for name := range previous {
		names[name] = true
	}
	for name := range current {
		names[name] = true
	}
	sorted := make([]string, 0, len(names))
	for name := range names {
		sorted = append(sorted, name)
	}
	sort.Strings(sorted)
	for _, name := range sorted {
		before, had := previous[name]
		after, has := current[name]
		switch {
		case has && (!had || before != after):
			log.Printf("provider discovery failed provider=%s error=%q", name, after)
		case had && !has:
			log.Printf("provider discovery recovered provider=%s", name)
		}
	}
}
