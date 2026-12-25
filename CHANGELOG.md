# Changelog

## Unreleased

- The warning on a send to an offline Antigravity session that was attached says that a prompt in that conversation reconnects it.

## 0.4.17

- The helper finds `claude` and `codex` in `~/.local/bin`, `~/.claude/local` and `~/.npm-global/bin` when they are not on its PATH. A missing CLI is no longer silent: the helper logs a `discovery` event when a provider error starts, changes or clears; the error names the executable and the PATH searched; Codex delivery holds with no submission attempted.
- The hub keeps each node's discovery errors (`executable not found` or `discovery unavailable`) and shows them in the node summaries. A send to, or an expiry for, an offline session whose node reports such an error says why.
- Go helper: the same lookup in ~/.local/bin, ~/.claude/local and ~/.npm-global/bin on Linux, `executable not found` published for a missing provider CLI, and a log line when a provider discovery error starts, changes or clears.

## 0.4.16

- The dashboard can use a loopback-only upstream behind an authenticating reverse proxy for single sign-on. Existing password-based deployments keep their current configuration.

## 0.4.15

- The installer and helper report the path when they update the AGY plugin rules.

## 0.4.14

- The installed AGY plugin rules file is Rookery-managed and is overwritten with the shipped rules on install and helper startup.

## 0.4.13

- Native deliveries identify the sender and message kind in their header. The receiving session applies its configured instructions and permissions.

## 0.4.12

- The Eurasian jay portrait now plays a call recorded in Oslo by Ryan Hodnett.

## 0.4.11

- Nests have individual portraits in the overview, filters and nest profile. Both Corvids themes have matching artwork. Other themes use the photo portraits.

## 0.4.10

- Caws, Rooks and Nests share a page frame and bottom online bar. The bar
  shows avatar links on phones and reserves space for the bottom safe area.
- Nest icons show helper status. Table headings sort in either direction and
  remember the selection. Pair tiles open conversations and names open profiles.
- Select a Corvids profile portrait to play or stop its species call. The
  Rookery logo sends a flock across the viewport, and a full reload replays it.

## 0.4.9

- A flock of rooks crosses the dashboard on the first visit in a tab. In Settings,
  choose **On** for a single rook on new caws, or **Off** to disable flights.
  The dashboard honors the browser’s reduced-motion preference.

## 0.4.8

- Corvids profiles have a speaker button that plays the depicted species’ call
  on demand. Each recording links to its source and license.

## 0.4.7

- The Nests dashboard shows each helper’s heartbeat, version, platform, rooks
  and message activity, including connected helpers with no open sessions.
- Nest profiles show 7- and 30-day uptime and a 30-day outage timeline.
  Updated helpers report clean shutdowns and detected sleep separately.
- Rook profiles show activity above recent caws. Rook and nest activity
  charts show a calendar of daily totals for histories longer than 30 days.

## 0.4.6

- The dashboard tabs are Caws and Rooks. Open a session profile by clicking
  its name or avatar. Select one or more Nests to filter the Rooks table by node.
- The profile keeps daily activity beneath identity and statistics. Recent
  messages scroll inside the adjacent card on desktop.

## 0.4.5

- Session profiles show separate sent and received delivery outcomes. Reply
  times use the earlier recorded host receipt or inbox read.
- Profile queries use indexed session keys and limit recent activity and
  partner results. Dashboard navigation reuses the online session list.

## 0.4.4

- The Conversations dashboard shows online sessions in a horizontal strip.
  Names and status rings remain visible next to the conversation list.
- Open a session avatar to see its profile, message counts, daily activity,
  partners and recent conversations.

## 0.4.3

- Sessions rows show the same themed avatars and provider badges as the
  Conversations rail and transcript. Offline rows appear dimmed.

## 0.4.2

- Conversations shows one transcript per pair of sessions, including separate
  sends in both directions. Reply quotes still point to the original message.
- The Sessions view and online rail show the most recent status change first.

## 0.4.1

- Browse Conversations in a chat view with an online session rail, quoted
  replies, delivery states and six bundled avatar themes.
- Search session names and retained message text with Unicode case folding.
  Unread badges count unread messages awaiting delivery.
- The node rename procedure now includes a preflight check for queued mail.

## 0.4.0

- Send to the visible session name, optionally scoped by node and provider, or
  use a node/provider shorthand. The hub requires one online enrolled match.
  An exact address still reaches an offline enrollment and reports when the
  queued message expires.
- The CLI and MCP directories show online sessions by default. Use `list --all`
  or `peers(all: true)` to include offline sessions.
- Codex subagents report to their parent and collaborate through PRs. The
  helper excludes them from discovery and rejects their MCP calls. Discovery
  also skips untitled threads that cannot accept direct input.
- Aliases enter their final compatibility release. They no longer protect
  stale sessions from cleanup. Upgrade the hub before updating helpers.

## 0.3.5

- The helper retries synchronization when SQLite is busy or locked and reports
  the error in health until synchronization succeeds.
- If a background worker stops unexpectedly, the helper reports the failure and
  exits with a nonzero status so the service manager can restart it.

## 0.3.4

- The dashboard can be served under a host name behind a reverse proxy.
  `--conversations-listen` accepts any address, and `--conversations-host NAME`
  (repeatable) names the hosts it answers to besides loopback. A listener
  beyond loopback requires at least one host name. Serve it over HTTPS and
  restrict the route; see `docs/operations.md`.

## 0.3.3

A read-only dashboard on the hub: conversations and the state of every session
in the fleet. The hub protocol gains optional fields only; 0.3.2 helpers keep
working against a 0.3.3 hub.

- Conversations dashboard. `hub serve --conversations-listen HOST:PORT
  --conversations-password-hash-file FILE` starts a separate read-only listener
  with its own `viewer` credential: recent threads, host, agent and status
  filters, and a chronological transcript with reply links and delivery states.
  Both flags must be given together and the hash file is validated at startup.
  Keep the listener on loopback and off any ingress; see `docs/operations.md`.
- Sessions view on the same listener, and `rookery sessions [--watch N]` in the
  terminal: every session with its node, provider, name, status, what it is
  waiting for, time in that status, tmux `session:window` and working
  directory. Waiting sessions sort first. `GET /sessions` serves the same data
  as JSON behind the viewer credential.
- `publish` accepts optional `waiting_for`, `tmux` and `cwd` per session. The
  hub records `status_since` itself. `cwd` is shown only to the session's own
  node and to the viewer.
- An invalid optional value is dropped and counted instead of failing the
  publish: the reply carries `invalid_metadata`, helpers log it, and the hub
  exports `rookery_hub_invalid_session_metadata_total`.
- The hub keeps terminal message bodies for 30 days (was seven), so the
  dashboard can show recent transcripts. Anything that can read the hub
  database or sign in as `viewer` can read them for that long.
- The Go helper publishes the same session details on Linux and has the
  `sessions` command. Releases still ship no Go binaries.

## 0.3.2

Mail no longer expires silently, and new sessions no longer start unreachable.
The hub protocol is unchanged apart from the added fields below; 0.3.1 helpers
keep working against a 0.3.2 hub.

- `send` defaults to a 12-hour lifetime (was one hour) in the client, the CLI,
  the MCP `send` tool and the hub. `reply` stays at 24 hours.
- Expired messages say why: `detail` names the recipient's state at expiry
  (`waiting on a dialog`, `busy`, `offline`, ...) and the last hold reason;
  `expired_while` gives the state alone. The sender's helper puts one notice
  into the sending session when its message expired undelivered.
- `rookery auto-enroll on|off` enrolls every session the helper discovers (off
  by default, applied at the next discovery, kept by `configure`, shown by
  `doctor`). The hub records `disable` and lists it as `disabled`; a disabled
  session is never auto-enrolled.
- The hub forgets sessions unseen for seven days, enrolled or not; aliased and
  disabled sessions are kept.
- Enrollment errors name the session, say whether sender or recipient, and give
  the next step.
- The repository now includes the experimental native Go helper (`go/`, see
  `docs/go-port.md`). It supports `send` defaults, `auto-enroll` and the
  `disabled` marker, but does not yet post expiry notices. Releases ship no Go
  binaries.

## 0.3.1

Reduce the tokens Rookery puts in front of a model. Client methods, the CLI, the
hub protocol, read durability, delivery and idempotency are unchanged.

- Native delivery text is shorter: one boundary line, a compact one-line JSON
  envelope, and a reply hint for asks only. `conversation` is omitted when it
  equals `in_reply_to`.
- MCP `send` and `reply` return `id`, the resolved recipient as `to`, the stored
  `kind` and `status`, plus every reconciliation field the result carries,
  without the body echo. `status(message_id)` omits the body. `verbose: true`
  returns the full record.
- MCP `inbox` summarises messages already fetched (`body_omitted: true`);
  unread mail and mail that expired unread stay whole. `include_read: true`
  returns every body.
- MCP `peers` rows are `key` and `status`, with `name` and `alias` only when
  they add information; offline peers read `unknown`.
- Shorter MCP instructions and tool descriptions; updated agent rules preserve
  delegation and recovery safeguards. String limits moved out of the public
  tool schema; validation is unchanged.

## 0.3.0

First public release.
