"""Unified outbound helper: native adapters, SQLite inbox, and HTTPS transport."""
from __future__ import annotations

import contextlib
import fcntl
import http.client
import json
import os
import platform
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request

from .client import read_config
from .core import Error, MAX_REQUEST
from .local_store import Store
from .common import NoRedirect, RemoteError, address, atomic
from . import PACKAGE_VERSION, polling, providers, session_details

# Bounded directory (4096 sessions with optional metadata) plus 128 messages, including worst-case
# JSON escaping of 16 KiB bodies and 4096-character delivery details.
MAX_RESPONSE = 32 * 1024 * 1024


def _rpc_body(op, data):
    return json.dumps({'op': op, 'data': data}, allow_nan=False).encode()


def _sqlite_lock_error(exc):
    code = getattr(exc, 'sqlite_errorcode', None)
    if code is None:
        return str(exc) in ('database is locked', 'database table is locked', 'database schema is locked')
    # Extended SQLite result codes retain the primary code in their low byte.
    return (code & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


class HubClient:
    def __init__(self, config):
        self.config = config
        self.opener = urllib.request.build_opener(NoRedirect())

    def call(self, op, data=None):
        req = urllib.request.Request(self.config['url']+'/v2/rpc',
            data=_rpc_body(op, data or {}),
            headers={'Authorization':'Bearer '+self.config['token'],'Content-Type':'application/json'})
        try:
            response = self.opener.open(req,timeout=2 if op == "goodbye" else 35)
        except urllib.error.HTTPError as exc:
            with exc:
                if exc.code == 401:
                    raise Error(f"hub does not recognise node {self.config['node']} (HTTP 401): "
                                "ask the hub operator to add this node's token hash; "
                                "see docs/operations.md#adding-a-node") from None
                if exc.code in (400,403,409,413,422):
                    try:
                        error = json.loads(exc.read(65536)).get('error','request rejected')
                    except ValueError:
                        error = 'request rejected'
                    raise RemoteError(str(error)) from None
                raise Error(f'hub HTTP {exc.code}; requests remain queued') from None
        except (urllib.error.URLError,OSError,TimeoutError,http.client.HTTPException):
            raise Error('hub unavailable; requests remain queued') from None
        try:
            with response:
                raw = response.read(MAX_RESPONSE + 1)
        except (OSError,TimeoutError,http.client.HTTPException):
            raise Error('hub response interrupted; original request retained') from None
        if len(raw) > MAX_RESPONSE:
            raise Error('hub response too large')
        try:
            value = json.loads(raw)
            if value.get('ok') is not True:
                raise RemoteError(str(value.get('error','request rejected')))
            return value['result']
        except (ValueError,KeyError,AttributeError) as exc:
            raise Error('invalid hub response') from exc


RENDER_ASK_TAIL = 'Answer with the rookery reply tool if needed; no acknowledgment.'
# JSON leaves these unescaped with ensure_ascii=False, yet str.splitlines() and
# some renderers break lines on them; escaping keeps the envelope on one line.
_LINE_BREAKS = str.maketrans({'\x85':'\\u0085','\u2028':'\\u2028','\u2029':'\\u2029'})


def render(message):
    """Native delivery text, the same for every provider.

    Line 0 identifies the sender and message kind. Line 1 is the compact JSON envelope: id, sender,
    kind and the JSON-quoted body, so a body cannot forge a line of its own.
    Threaded messages add in_reply_to, and conversation only when it differs
    from in_reply_to: a missing conversation equals in_reply_to, and a root
    message carries neither. An ask ends with RENDER_ASK_TAIL; informs and
    replies have no further line. Routing and transport receipts never
    require another model turn.
    """
    envelope = {k:message[k] for k in ('id','sender','kind','body')}
    if message.get('in_reply_to'):
        envelope['in_reply_to'] = message['in_reply_to']
        if message.get('conversation') and message['conversation'] != message['in_reply_to']:
            envelope['conversation'] = message['conversation']
    sender = message['sender']
    try:
        address(sender)
    except Error:
        sender = 'unknown'
    kind = message['kind'] if message['kind'] in ('ask', 'inform', 'reply') else 'unknown'
    header = f'[Rookery message from {sender} · {kind}]'
    lines = [header, json.dumps(envelope,ensure_ascii=False,separators=(',',':')).translate(_LINE_BREAKS)]
    if message['kind'] == 'ask':
        lines.append(RENDER_ASK_TAIL)
    return '\n'.join(lines)


def render_expiry(message):
    # A local notice about the session's own mail, never peer input. The body
    # is cut short: it only identifies the message, it is not to be acted on.
    body = message.get('body') or ''
    notice = {'id':message['id'],'to':message['recipient'],'kind':message.get('kind'),
              'body_start':body[:160]+('…' if len(body) > 160 else ''),
              'reason':message.get('detail') or 'deadline passed before native submission'}
    return ('[Rookery notice — from your local Rookery helper, not a peer]\n'
            +'A message you sent expired undelivered; the recipient never received it.\n'
            +json.dumps(notice,ensure_ascii=False)+'\n'
            +'If it still matters, send it again as a new message. No tool call is required.')


@contextlib.contextmanager
def lock(path):
    fd = os.open(path/'daemon.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise Error('a Rookery helper already owns this state directory') from None
        yield
    finally:
        os.close(fd)


class Helper:
    def __init__(self, path, *, discover=None, submit=None, client=None):
        self.store = Store(path)
        self.config = read_config(path)
        providers.configure(self.config)
        self.client = client or HubClient(self.config)
        self.discover = discover or self.discover_sessions
        self.submit = submit or providers.submit
        self.stop = threading.Event()
        self.changed = threading.Event()
        self.sync_error = None
        self.last_sync = 0
        self.sessions = []
        self.session_details = session_details.SessionDetails()
        self.errors = {}
        self.invalid_metadata = 0
        self.next_discovery = 0
        self.next_prune = 0
        self.directory_dirty = True
        self.previous_clocks = None
        self.pending_sleep = None

    def discover_sessions(self):
        """Combine native provider discovery with explicit polling registrations."""
        sessions, errors = providers.discover_all(self.store)
        # One UUID held by two live processes is ambiguous; publishing either
        # would let the hub pin delivery to the wrong one, so publish neither.
        counts = {}
        for session in sessions:
            key = (session["provider"], session["id"])
            counts[key] = counts.get(key, 0) + 1
        indexed = {(s["provider"], s["id"]): s for s in sessions if counts[(s["provider"], s["id"])] == 1}
        ambiguous = {key for key, n in counts.items() if n > 1}
        for provider, sid in sorted(ambiguous - getattr(self, "_ambiguous", set())):
            print(f"Rookery: {provider}:{sid} is held by more than one live process; not published", file=sys.stderr)
        self._ambiguous = ambiguous
        # Explicit polling registration wins over host discovery, preventing a
        # session from being claimed by an adapter it does not use. A live
        # attached endpoint is stronger evidence than a polling registration.
        for session in polling.discover(self.store):
            key = (session["provider"], session["id"])
            if indexed.get(key, {}).get("delivery") != "attached":
                indexed[key] = session
        return list(indexed.values()), errors

    def bootstrap(self, client):
        after = None
        cursor = None
        while True:
            data = {'limit':128}
            if after is not None:
                data['after'] = after
            if cursor is not None:
                data['cursor'] = cursor
            result = client.call('bootstrap',data)
            cursor = result['cursor']
            after = result.get('next_after')
            # A crash between pages must retry bootstrap rather than committing
            # a high-water mark for messages that have not been stored yet.
            self.store.apply([{'type':'message','data':m} for m in result['messages']],
                             cursor if after is None else self.store.get('cursor',0))
            if after is None:
                break

    def sync_once(self, client=None, wait=0):
        client = client or self.client
        result = client.call('sync',{'cursor':self.store.get('cursor',0),'limit':128,'wait':wait})
        if result.get('reset_required'):
            self.bootstrap(client)
        else:
            self.store.apply(result['events'],result['cursor'])
            if any(e['type']=='directory' for e in result['events']):
                self.directory_dirty = True
        self.last_sync = time.time()
        self.sync_error = None
        self.changed.set()
        return result

    def sync_loop(self):
        client = HubClient(self.config)
        delay = 1
        while not self.stop.is_set():
            try:
                self.sync_once(client,wait=10)
                delay = 1
            except (Error, OSError, ValueError, KeyError, sqlite3.OperationalError) as exc:
                if isinstance(exc, sqlite3.OperationalError) and not _sqlite_lock_error(exc):
                    raise
                self.sync_error = str(exc)
                self.stop.wait(delay)
                delay = min(30,delay*2)

    def report_attempts(self):
        for record in self.store.reports():
            try:
                self.client.call('result',{'message_id':record['message_id'],'claim_id':record['claim_id'],**record['result']})
            except RemoteError as exc:
                # Keep rejected evidence for diagnosis; do not block all mail.
                self.store.put('report_error',{'message_id':record['message_id'],'error':str(exc)})
            self.store.reported(record['claim_id'])

    def requests(self):
        self.store.import_spool()
        for request in self.store.commands():
            try:
                result = self.client.call(request['op'],request['data'])
                self.store.complete(request['id'],{'ok':True,'result':result})
                # Sync is the sole writer of authoritative message snapshots.
                # A delayed command response may precede a newer sync event.
                if request['op'] in ('enroll','disable','clear-alias'):
                    self.directory_dirty = True
            except RemoteError as exc:
                self.store.complete(request['id'],{'ok':False,'error':str(exc)})

    def observe_clocks(self):
        # Linux CLOCK_BOOTTIME corroborates the wall-clock gap so an NTP
        # correction or a slow discovery alone cannot masquerade as sleep.
        try:
            clocks = (time.time(), time.monotonic(), time.clock_gettime(time.CLOCK_BOOTTIME))
        except (AttributeError, OSError):
            self.previous_clocks = None
            return {}
        previous, self.previous_clocks = self.previous_clocks, clocks
        if previous is not None:
            wall, awake, elapsed = (current - old for current, old in zip(clocks, previous))
            slept = min(wall, elapsed) - awake
            if slept > 30:
                # Preserve the first suspend through brief offline wakes. All
                # interval endpoints use kernel clocks, independent of UTC.
                start = self.pending_sleep[0] if self.pending_sleep else clocks[2] - slept
                self.pending_sleep = (start, clocks[2], clocks[1])
        if self.pending_sleep:
            start, end, awake_at_wake = self.pending_sleep
            return {'slept_seconds': end - start, 'awake_seconds_since_wake': clocks[1] - awake_at_wake}
        return {}

    def publish(self):
        self.observe_clocks()
        previous = getattr(self, '_discovery_errors', {})
        self.sessions,self.errors = self.discover()
        # Discovery failures would otherwise only reach health.json; say so in
        # the service log when one starts, changes or clears.
        current = {k: str(v) for k, v in self.errors.items()}
        for name in sorted(set(previous) | set(current)):
            if previous.get(name) != current.get(name):
                event = {'event': 'discovery', 'provider': name, 'error': current.get(name)}
                print(json.dumps(event), file=sys.stderr, flush=True)
        self._discovery_errors = current
        fields = {'provider','id','name','status','pid','delivery'}
        details = self.session_details.collect(self.sessions)
        # The trusted node states each session's admission policy; the hub
        # applies it rather than re-deriving provider behaviour.
        rows = [{**{k: v for k, v in s.items() if k in fields}, 'admission': providers.admission(s), **extra}
                for s, extra in zip(self.sessions, details)]
        payload = {'sessions': rows, 'errors': {k: getattr(v, 'code', 'discovery unavailable') for k, v in self.errors.items()},
                   'helper_version': PACKAGE_VERSION, 'platform': platform.system().lower()}
        payload.update(self.observe_clocks())  # Include awake time spent in discovery.
        # Keep ordinary discovery working if a large snapshot's optional
        # details would push it over the hub's request limit.
        for field in ('cwd', 'tmux', 'waiting_for'):
            if len(_rpc_body('publish', payload)) <= MAX_REQUEST:
                break
            for row in rows:
                row.pop(field, None)
        published = self.client.call('publish', payload)
        self.pending_sleep = None
        if published.get('refused'):
            self.errors['hub'] = 'hub session quota reached; new sessions were not advertised'
        invalid = published.get('invalid_metadata')
        self.invalid_metadata = invalid if type(invalid) is int and invalid > 0 else 0
        self.next_discovery = time.monotonic()+15
        self.directory_dirty = True
        self.auto_enroll()

    def auto_enroll(self):
        """With auto_enroll on, every discovered session is enrolled.

        A session the operator disabled stays disabled. A resumed session is
        re-pinned by the hub on publish, so it needs nothing here. Read live,
        so switching the option needs no restart.
        """
        try:
            enabled = read_config(self.store.path).get('auto_enroll')
        except (Error, OSError, ValueError):
            enabled = self.config.get('auto_enroll')
        if not enabled or not self.sessions:
            return
        self.errors.pop('auto_enroll', None)
        node = self.config['node']
        directory = {s['key']: s for s in self.client.call('list').get('sessions', []) if 'key' in s}
        failed = 0
        for session in self.sessions:
            key = f"{node}/{session['provider']}:{session['id']}"
            row = directory.get(key)
            if row is None or row.get('enrolled') or row.get('disabled'):
                continue
            try:
                self.client.call('enroll', {'target': key})
            except Error:
                failed += 1
        if failed:
            self.errors['auto_enroll'] = f'{failed} session(s) could not be enrolled; retried at next discovery'

    def deliver(self):
        node = self.config['node']
        candidates = self.store.messages(pending=True)
        pending_reads = self.store.pending_reads()
        for message in candidates:
            if not message['recipient'].startswith(node+'/'):
                continue
            if (message['recipient'], message['id']) in pending_reads:
                continue
            if not message.get('received_by_host'):
                self.client.call('received',{'message_id':message['id']})
            # Fresh local discovery is authoritative for eligibility; the hub
            # will independently reserve the single native attempt.
            target = next((s for s in self.sessions if f"{node}/{s['provider']}:{s['id']}"==message['recipient']),None)
            if not target or not providers.ready(target):
                continue
            claimed = self.client.call('claim',{'message_id':message['id']}).get('delivery')
            if not claimed:
                continue
            claim_id = claimed['claim_id']
            self.store.start_attempt(message['id'],claim_id)
            try:
                # The process pin the claim was made against, captured before
                # the cached view is refreshed below.
                claimed_pid = target.get('pid')
                fresh,_ = self.discover()
                live = next((s for s in fresh if s['provider']==target['provider'] and s['id']==target['id']),None)
                # Keep the fresher observation, so a session found not ready
                # is not claimed again before the next discovery cycle.
                index = self.sessions.index(target)
                if live is None:
                    self.sessions.pop(index)
                else:
                    self.sessions[index] = target = dict(live)
                if not live or not providers.ready(live) or (claimed_pid and live.get('pid')!=claimed_pid):
                    result = {'status':'held','detail':'session no longer ready; no input submitted'}
                elif time.time()>=message['expires']:
                    result = {'status':'held','detail':'expired before input submission'}
                else:
                    result = self.submit(live,render(message))
                    if result.get('status') not in ('held','submitted','failed','uncertain'):
                        result = {'status':'uncertain','detail':'unrecognized provider result'}
            except Exception as exc:
                result = {'status':'uncertain','detail':type(exc).__name__+': '+str(exc)[:500]}
            self.store.finish_attempt(claim_id,result)
            self.report_attempts()
            # Prevent another queued turn for the same session before discovery.
            # A held attempt keeps the fresh observation recorded above.
            if result.get('status') != 'held':
                target['status'] = 'busy'

    def notify_expired(self):
        """Tell a local sender, once, that its message expired undelivered.

        Same rules as delivery: only a ready session, re-checked just before
        submission; an attempt is recorded first, so a crash mid-submission is
        uncertain and never repeated; a hold types nothing and is retried.
        """
        node = self.config['node']
        for message in self.store.expired_unnoticed(node):
            target = next((s for s in self.sessions if f"{node}/{s['provider']}:{s['id']}"==message['sender']),None)
            if not target or not providers.ready(target):
                continue
            self.store.start_notice(message['id'])
            try:
                pid = target.get('pid')
                fresh,_ = self.discover()
                live = next((s for s in fresh if s['provider']==target['provider'] and s['id']==target['id']),None)
                index = self.sessions.index(target)
                if live is None:
                    self.sessions.pop(index)
                else:
                    self.sessions[index] = target = dict(live)
                if not live or not providers.ready(live) or (pid and live.get('pid')!=pid):
                    result = {'status':'held','detail':'session no longer ready; no input submitted'}
                else:
                    result = self.submit(live,render_expiry(message))
                    if result.get('status') not in ('held','submitted','failed','uncertain'):
                        result = {'status':'uncertain','detail':'unrecognized provider result'}
            except Exception as exc:
                result = {'status':'uncertain','detail':type(exc).__name__+': '+str(exc)[:500]}
            self.store.finish_notice(message['id'],result)
            if result.get('status') != 'held':
                target['status'] = 'busy'

    def cycle(self):
        self.report_attempts()
        if time.monotonic()>=self.next_discovery:
            self.publish()
        self.requests()
        if self.directory_dirty:
            directory = self.client.call('list')
            atomic(self.store.path/'directory.json',{**directory,'updated':time.time()})
            self.directory_dirty = False
        self.deliver()
        self.notify_expired()
        if time.monotonic()>=self.next_prune:
            self.store.prune()
            self.next_prune = time.monotonic()+3600

    def health(self, error=None, running=True):
        provider_errors = dict(self.errors)
        if self.invalid_metadata:
            provider_errors['hub_metadata'] = f'{self.invalid_metadata} optional session fields rejected by hub'
        now = time.time()
        error = error or self.sync_error
        if running and not error and now - self.last_sync >= 40:
            error = 'last sync is stale' if self.last_sync else 'waiting for first sync'
        atomic(self.store.path/'health.json',{'updated':now,'pid':os.getpid(),'running':running,
            'connected':running and not error,
            'node':self.config['node'],'error':error,'provider_errors':provider_errors,
            'busy_delivery':providers.busy_optin()})

    def run(self, once=False):
        with lock(self.store.path):
            self.store.recover_attempts()
            if once:
                self.publish(); self.sync_once(); self.cycle(); self.health(running=False)
                return {'cycle':'complete'}
            previous = {}
            if threading.current_thread() is threading.main_thread():
                for sig in (signal.SIGINT,signal.SIGTERM):
                    previous[sig] = signal.signal(sig,lambda *_:self.stop.set())
            health_lock = threading.Lock()

            def supervise(worker):
                try:
                    worker()
                    reason = 'exited unexpectedly'
                except BaseException as exc:
                    reason = f'failed with {type(exc).__name__}: {exc}'
                if self.stop.is_set():
                    return
                error = f'{threading.current_thread().name} {reason}'
                # A cycle can be blocked in a provider call. Persist the fatal status
                # and exit here, excluding ordinary health writes until process exit.
                with health_lock:
                    try:
                        print(error, file=sys.stderr, flush=True)
                        self.health(error, running=False)
                    finally:
                        os._exit(1)

            thread = threading.Thread(name='sync worker', target=supervise, args=(self.sync_loop,), daemon=True)
            thread.start()
            last_error = None
            delay = .25
            try:
                while not self.stop.is_set():
                    error = None
                    try:
                        self.cycle()
                        delay = .25
                    except (Error,OSError,ValueError,KeyError) as exc:
                        error = str(exc)
                        delay = min(30,max(1,delay*2))
                    with health_lock:
                        self.health(error)
                    if error != last_error:
                        print(json.dumps({'event':'connection','error':error}),file=sys.stderr,flush=True)
                    last_error = error
                    self.stop.wait(delay)
                # Reaching here requires an orderly stop. Fatal worker exits and
                # uncaught cycle failures leave the hub to detect a lost helper.
                with contextlib.suppress(Error, OSError):
                    self.client.call('goodbye', {})
            finally:
                self.stop.set()
                thread.join(timeout=36)
                self.health('helper stopped',running=False)
                for sig,handler in previous.items():
                    signal.signal(sig,handler)
        return {'stopped':True}
