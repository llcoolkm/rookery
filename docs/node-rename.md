# Rename a Rookery node

A node name is part of each session key and determines which mail a token can
access. These commands change a Python helper on Linux/systemd from `server`
to `server01`. Run helper commands as its service account in one Bash shell.
Use the installed v0.4.0 executable and its actual state path.

## Inventory the hub and agree on mail disposition

Use the operator checkout that contains both scripts. The deployed v0.4.0 hub
and helpers support this procedure. For the Kubernetes installation below, run
these commands on the operator's host. Verify the namespace, Deployment,
database path and mounted token-file path from the running Deployment.

```sh
kubectl -n rookery get deployment rookery-hub -o jsonpath='{.spec.template.spec.containers[0].args}'
kubectl -n rookery exec deploy/rookery-hub -- ls /data/state
deploy/kubernetes/hub-node.sh list
umask 077
report=$(mktemp)
kubectl -n rookery exec -i deploy/rookery-hub -- python - \
  /data/state/hub.sqlite3 server server01 \
  < scripts/node_rename_preflight.py > "$report" &&
  jq '{observed_utc, old: .old.row_counts, new: .new.row_counts,
       destination_has_hub_state, old_messages_by_direction_and_status}' "$report"
jq -c '.messages_to_review[] | select(.status == "pending" or
  .status == "dispatching" or .status == "uncertain")' "$report"
```

The report is a point-in-time inventory. Check that the old token entry
exists, that the destination is free in the token map, and that the report
shows no pre-existing destination identity. Treat a collision as a separate
identity reconciliation. Repeat the inventory after quiescing senders and
the old helper. Store the final report with the cutover record. Before modifying credentials,
keep a consistent hub snapshot following the [backup procedure](operations.md#backups).

The token hash determines which node the hub authenticates. Changing its key
does not rewrite any of the following state:

| Hub data | What happens on rename |
| --- | --- |
| Node heartbeat, sessions, enrollments, explicit disables and compatibility aliases | The new helper publishes fresh keys. Old rows become offline and follow normal retention. Explicit disables persist under the old keys. Review the old enrollment policy before turning on automatic enrollment for the new identity. |
| Message sender and recipient indexes, JSON addresses, replies and ID bindings | History and the right to acknowledge or reply stay with the original identities. Current exact keys may still accept mail for a retained offline enrollment. Retire old addresses in every sender. |
| Events and sync cursors | Old node-addressed events stay in the old audience. Fresh helper state bootstraps the new identity. |
| Request replay and expiry records | Deduplication is scoped to the authenticated node. Keep the old spool, results and attempt journals with the old state. |

Drain both directions while the old identity can still send, receive, and
reply. Review unread mail, open asks, and attempts already dispatched or
submitted. A missing acknowledgment does not establish that delivery failed.
Resolve uncertain outcomes with the participants before any resend. If an old
pending item still needs action after cutover, have its originator send a new
message to the confirmed new key after checking the old outcome. Include the
old ID for context. Leave deliberately expiring mail at its original address.
Existing addressed messages can still arrive under old keys after the first
inventory; check again after switching senders.

## Prepare the helper

```bash
set -euo pipefail
set +x
umask 077
old=server
new=server01
unit="rookery-helper@$(id -un).service"
systemctl show "$unit" -p User -p ExecStart -p FragmentPath
# Set these from ExecStart, including any non-default --state-dir.
rk="$HOME/.local/share/rookery/venv/bin/rookery"
state="$HOME/.local/state/rookery-v1"
test -x "$rk"
test "$(jq -er .node "$state/config.json")" = "$old"
test "$(stat -c %u "$state")" = "$(id -u)"
"$rk" --state-dir "$state" health | jq -e --arg n "$old" \
  '.node == $n and .running and .connected and (.stale == false)'
work=$(mktemp -d -- "$(dirname -- "$state")/.rookery-node-rename.XXXXXXXX")
printf 'Keep this private cutover directory for rollback: %s\n' "$work"
fresh="$work/new"
mkdir -m 700 "$fresh"
```

Record which helper integrations use this path. Check explicit
`ROOKERY_SESSION`, `--as`, `mcp --session`, actor/recipient keys, shell
wrappers, polling registrations and attached endpoints. A binding containing
`server/provider:uuid` will still refer to `server` after the cutover.
Harness-derived identities and node-relative `provider:uuid` bindings take
the node from the client configuration when the client is constructed.

Pause local CLI/MCP writes, incoming sends to the old keys and automation on
other hosts that addresses them. For a systemd watchdog, record whether the
timer was active, stop it, and let any running service invocation finish.
The cr-watchdog operator should check both `lead` and `codex` addresses in
its active config (default `~/.config/cr-watchdog.json`) plus its sender
binding. Keep a copy of every changed external configuration for rollback.

```bash
# When cr-watchdog is installed:
watchdog_was_active=$(systemctl is-active cr-watchdog.timer || true)
sudo systemctl stop cr-watchdog.timer
while systemctl is-active --quiet cr-watchdog.service; do sleep 2; done
```

Leave the old helper connected until locally admitted commands and outstanding
delivery reports are settled. This check reads counts only. Inspect old
`results/` for the disposition of outstanding request IDs. The hub preflight
above accounts separately for mail waiting at the hub.

```bash
check_local_drain() {
  local spool commands attempts
  spool=$(find "$state/spool" -maxdepth 1 -name '*.json' -printf x | wc -c)
  commands=$(sqlite3 -readonly "$state/helper.sqlite3" 'SELECT count(*) FROM commands')
  attempts=$(sqlite3 -readonly "$state/helper.sqlite3" 'SELECT count(*) FROM attempts WHERE reported=0')
  printf 'spool=%s commands=%s unreported_attempts=%s\n' "$spool" "$commands" "$attempts"
  [[ "$spool" == 0 && "$commands" == 0 && "$attempts" == 0 ]]
}
check_local_drain
"$rk" --state-dir "$state" list --all > "$work/old-directory.json"
sudo systemctl stop "$unit"
check_local_drain
```

If the final check finds new work, keep the old credentials active, restart
the old helper, find the remaining producer and repeat the drain. Stop live
polling registrars and attached endpoints before moving the directory. Keep
their registration instructions for the new state.

Configure the new directory using the old URL and bearer token. The token-map
rename on the hub preserves this token's hash. Keep the private token out of
the terminal, shell history and command arguments. Configuring a different
node in an existing directory is rejected by the helper.

```bash
jq -er .token "$state/config.json" > "$fresh/node.token"
http_args=()
if jq -e '.allow_http_loopback == true' "$state/config.json" >/dev/null; then
  http_args+=(--allow-http-loopback)
fi
"$rk" --state-dir "$fresh" configure --node "$new" \
  --url "$(jq -er .url "$state/config.json")" --token-file "$fresh/node.token" "${http_args[@]}"
jq -s '.[0] + (.[1] | with_entries(select(.key == "busy_delivery"))) + {auto_enroll:false}' \
  "$fresh/config.json" "$state/config.json" > "$fresh/config.tmp"
mv -- "$fresh/config.tmp" "$fresh/config.json"
if [[ -f "$state/service.json" ]]; then
  cp -p -- "$state/service.json" "$fresh/service.json"
fi
```

The two directories will exchange roles at the installed state pathname, so
the existing unit, wrapper and `service.json` continue to point there. The
old `helper.sqlite3`, WAL/SHM, cursor, cached directory, request spool,
attempts, results and `network/` stay together in the private archive. Copying
the old cursor could skip events for the new node. Replaying old spool files
or claims could repeat a send with the wrong identity.

## Switch hub authentication while the old helper is stopped

```sh
deploy/kubernetes/hub-node.sh rename server server01
```

The script moves the same hash in one version-checked Secret update, takes a
private backup and verifies readback. Allow time for kubelet projection. Check
the **mounted** token map on each serving hub pod before starting the new helper.
For the standard single-replica Deployment the following check prints only the
result and returns a failure while the old projection is still mounted:

```sh
kubectl -n rookery exec deploy/rookery-hub -- python -c '
import json, sys
with open("/etc/rookery-hub/tokens.json") as f:
    nodes = json.load(f)
ready = "server01" in nodes and "server" not in nodes
print("new identity mounted" if ready else "waiting for token projection")
sys.exit(0 if ready else 1)'
```

## Start the new helper

Proceed once the hub has accepted the credential change and the old helper is
stopped. Keep clients and watchdogs paused.

```bash
test ! -e "$work/old"
mv -T -- "$state" "$work/old"
mv -T -- "$fresh" "$state"
sudo systemctl start "$unit"
ready=false
for ((i=0; i<60; i++)); do
  if "$rk" --state-dir "$state" health | jq -e --arg n "$new" \
      '.node == $n and .running and .connected and (.stale == false)' >/dev/null; then
    ready=true
    break
  fi
  sleep 1
done
"$rk" --state-dir "$state" doctor
test "$ready" = true
"$rk" --state-dir "$state" list --all > "$work/new-directory.json"
jq -r --arg n "$old" '.sessions[] | select(.node==$n and (.disabled or .enrolled)) |
  [.provider,.id,.name,(if .disabled then "disabled" else "enrolled" end)] | @tsv' \
  "$work/old-directory.json"
```

Review the new directory against that inventory. Restore intended enrollments
and disables using the same provider and UUID under the new node. For each
reviewed row, set `provider` and `uuid` from its matching new directory entry
and run one of `"$rk" --state-dir "$state" enroll "$new/$provider:$uuid"` or
`"$rk" --state-dir "$state" disable "$new/$provider:$uuid"`. Check the helper
result and refreshed directory. Use freshly discovered sessions for enrollment. A previously disabled session that has
yet to appear cannot be disabled under its new key until it is discovered.
Keep auto-enroll off until exclusions are restored or the operator explicitly
chooses a different enrollment policy. Then restore the saved setting:

```bash
if jq -e '.auto_enroll == true' "$work/old/config.json" >/dev/null; then
  "$rk" --state-dir "$state" auto-enroll on
fi
```

Re-register live polling processes with their current PIDs and reattach
supported endpoints from their owning sessions. Update affected exact
addresses in watchdogs, scripts and session bindings. Reconnect long-lived
MCP clients so they construct clients for the new node. Verify the exact key
through `status` in each affected binding. For acceptance, use a designated
enrolled test peer and verify a fresh ask/reply in both directions with the
new canonical key. Confirm the watchdog's configured targets against the
directory before resuming it and other writers. Notify live sessions on all
affected hosts of their new exact addresses. Start new conversations for work
whose old thread can no longer receive replies.

For cr-watchdog, update only the intended address fields after checking the
UUIDs against the new directory. Stage the replacement in the config directory
for an atomic rename. Keep any other destination unchanged.

```bash
cfg="$HOME/.config/cr-watchdog.json"
cp -p -- "$cfg" "$work/cr-watchdog.before.json"
tmp=$(mktemp -- "${cfg}.XXXXXXXX")
jq --arg prefix "$old/" --arg dest "$new/" '
  def renamed: if type == "string" then
    (if startswith($prefix) then $dest + ltrimstr($prefix) else . end)
    else . end;
  (.lead, .codex) |= renamed' "$cfg" > "$tmp"
chmod --reference="$cfg" "$tmp"
mv -T -- "$tmp" "$cfg"
```

```bash
if [[ "${watchdog_was_active:-}" == active ]]; then
  sudo systemctl start cr-watchdog.timer
fi
```

## Roll back

Pause writers and the watchdog again. If any traffic reached the new identity,
capture a fresh hub preflight for both names and reconcile queued work and
delivery outcomes before reverting. A rollback changes which node can
authenticate. It cannot undo or transfer messages sent during acceptance.
Drain the new local state and stop the helper before switching credentials.

```bash
check_local_drain
sudo systemctl stop "$unit"
check_local_drain
```

```bash
check_local_drain
sudo systemctl stop "$unit"
check_local_drain
deploy/kubernetes/hub-node.sh rename server01 server
```

Repeat the mounted token check with the names reversed.

With the old credential mapping restored, put the saved old state back at the
same pathname. Preserve the entire new directory for reconciliation. If the
forward swap stopped after the first move, the state pathname is absent and
`$work/old` contains the old store. In that case skip the first move below.

```bash
test -d "$work/old"
test ! -e "$work/new-after-rollback"
if [[ -d "$state" ]]; then mv -T -- "$state" "$work/new-after-rollback"; fi
mv -T -- "$work/old" "$state"
sudo systemctl start "$unit"
"$rk" --state-dir "$state" health
```

Confirm fresh, connected health for the old node, restore saved external
configuration, reestablish its session bindings, and resume only the timers
that were active before cutover. Keep both node histories and rollback
archives private.
