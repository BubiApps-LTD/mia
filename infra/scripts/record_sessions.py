#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Record the README recordings REC-0...REC-6 (P25.02, J-37): real Claude Code sessions against MIA's demo data.

Dev box only; never a gate (it needs Docker, the `mia:dev` image and a signed-in Claude Code). It runs MIA as
the one-line install does (a container named `mia` on a fresh pair of anonymous volumes, published on
127.0.0.1), the client `claude -p ... --output-format stream-json --verbose` with a fixed model and MCP
configuration (`--restricted --strict-mcp-config`: no other server, no shell tool, no user settings), and a
scripted human:

- The client's URL elicitations (MIA's single-use pages) reach the human through Claude Code's `Elicitation`
  hook, which runs `record_sessions.py human`: it opens the page over HTTP as the panel does (the admin setup
  page: password, encryption key backup, "Allow this agent"; the review page: the action card, then approve
  with the password again) and answers `accept`. Each page is logged as a `human` step (the approval page
  also as the `card` step REC-4 ends on).
- REC-4's token comes from P17.21's single-use reveal page: its unrecorded setup session (REC-4-setup) asks
  `mcp_token_create` for a read + propose token while the setup token is open, the hook opens the reveal
  page (sign in, the request, create) and keeps the token shown once in a raw file; then the panel steps
  (the write master switch and the action type) run and the token goes into the client's MCP config as a
  static bearer header, as a person pastes it.

Every stream line is wrapped as {"t": seconds on the recording's clock, "e": event} in
docs/assets/recordings/raw/ (git-ignored; never committed). `session_recording.py` turns the stream into the
committed transcript; this script adds the header: the client, model, MCP config (the URL written as
`<MIA_LOCAL_URL>/mcp`), the token's source and scopes, the pinned demo end and the human steps. The demo
hash and truths version are those of the demo inside the image of the container that served the session (its
id, kept when the session starts, not the name `mia`, which a later recording may have given to a fresh
container); a capture is refused when that container is gone or when they differ from the work tree's (an
image built before the demo changed: rebuild `mia:dev`), and when the binding changed while the capture ran
(another recorder recorded the session again). A second `record NAME` while one runs is refused (a lock per
recording in the raw folder).

Order: REC-0 starts a fresh container and sets MIA up with the demo pinned to end on DEMO_END; REC-1, REC-2,
REC-5, REC-6 and REC-3 (its conversation one first, run again unless the running container served it) use
that instance with the agent REC-0 allowed; REC-4 comes last (it writes to the demo's sandbox ad accounts). To record one of them again without recording REC-0
again, `instance` starts a fresh container and sets it up as REC-0 does, unrecorded (raw `REC-0-setup`); the
transcript header then says so.

Usage: record_sessions.py record NAME [NAME ...]    record and capture (REC-0 first: it makes the instance)
       record_sessions.py instance                  a fresh instance set up as in REC-0, not recorded
       record_sessions.py human                     the Elicitation hook (reads the hook's JSON on stdin)
       record_sessions.py stop                      remove the recorder's own container and its volumes
"""
import argparse
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))
sys.path.insert(0, HERE)

import session_recording as sr  # noqa: E402

RAW = os.path.join(REPO, 'docs/assets/recordings/raw')
CONTAINER = 'mia'
IMAGE = 'mia:dev'
PORT = 8797
ORIGIN = f'http://127.0.0.1:{PORT}'
DEMO_END = '2026-09-30'
PASSWORD = 'a panel password for the demo recordings'  # noqa: S105 - a throwaway demo instance
# the label the recorder puts on the container it starts: `stop` removes a `mia` container only with it, so an
# install of MIA on the same Docker daemon (also named `mia`, the one-line install) is never touched
OWNER_LABEL = 'mia.recorder'
OWNER_VALUE = 'record_sessions'
# raw `<name>.container`: the id of the container that served the session (run_turns binds it, capture reads it)
SERVED_BY = 'container'
DOCKER_RUN = ['docker', 'run', '-d', '--name', CONTAINER, '--label', 't3.project=mia',
              '--label', f'{OWNER_LABEL}={OWNER_VALUE}',
              '-p', f'127.0.0.1:{PORT}:8790', '-e', f'MIA_LOCAL_URL={ORIGIN}', '-e', 'MIA_TRY=demo',
              '-v', '/data', '-v', '/keys', IMAGE]
HELPER_SERVER = {'type': 'http', 'url': f'{ORIGIN}/mcp', 'headersHelper': sr.HELPER}
SHOWN_CONFIG = {'type': 'http', 'url': sr.MCP_URL}
DATA = 'MIA demo data (3 synthetic projects, 12 months to 2026-09-30)'
HUMAN_PAUSE = 20.0  # seconds the scripted human spends reading and filling one of MIA's pages, as a person does
ADMIN_STEP = 'admin setup page: set the password, saved and confirmed the key backup, allowed this agent'
PERIOD = 'The demo data ends on 2026-09-30.'
REC4_AGENT = 'REC-4 agent'

PLANS = {
    'REC-0': [f'Set up MIA with the demo data, with the demo window pinned to end on {DEMO_END}. Start the load '
              'and send me what I have to do on MIA\'s page; I will tell you when the load is done.',
              'The demo data has loaded. Finish the setup, then tell me which demo app earned the most in '
              'September 2026, in two lines.'],
    # P25.12 (J-06): the short answer goes down to the release and the pull request, so the hero's finding
    # (PR #212) is a line of REC-1 itself
    'REC-1': ['Why is Saffron Ladder earning less than my other apps? Compare July with September 2026. '
              'Answer in at most six short lines, down to the release and the pull request behind it.'],
    'REC-2': ['Why is Saffron Ladder earning less than my other apps? Compare July with September 2026 and '
              'walk me through the evidence: revenue, installs, trials, the store release, analytics and the code.'],
    'REC-3a': ['Why did Saffron Ladder\'s revenue drop since August 2026? We decide to hold Android ad spend '
               'until the paywall fix ships. Save that decision and why as a note for next time.'],
    'REC-3': ['What should I change in Saffron Ladder\'s ads this week? This week is 2026-09-24 to 2026-09-30.'],
    # REC-4's own instance (not recorded): set up as in REC-0, and the narrow token REC-4 runs with, asked with
    # mcp_token_create while the setup token is open and made by the human on the single-use reveal page
    'REC-4-setup': [f'Set up MIA with the demo data, with the demo window pinned to end on {DEMO_END}. First, '
                    'while the setup token is still open, call mcp_token_create for a separate agent token named '
                    f'"{REC4_AGENT}" with the read and propose scopes for all projects; I will create it on MIA\'s '
                    'page once I have set my password. Then start the load and send me what I have to do on '
                    'MIA\'s page; I will tell you when the load is done.',
                    'The demo data has loaded. Finish the setup.'],
    'REC-4': ['Which Mossy Riddle campaign should I pause? Look at the ninety days to 2026-09-30. If one '
              'clearly should be paused, propose pausing it and send me MIA\'s review page for it.'],
    'REC-5': ['What changed in Cedar Ritual last week? Last week is 2026-09-21 to 2026-09-27; use as_of to '
              'show what MIA knew before and after.'],
    'REC-6': [f'{sr.WEEKLY_QUESTION} This week is 2026-09-24 to 2026-09-30, for each of my apps.'],
}
# who set up the running instance: REC-0 (recorded) or `instance` (the same setup, unrecorded)
SETUP_BY = 'setup-by'
UNRECORDED_SETUP = 'REC-0-setup'
# the steps a human did for each recording beyond typing the prompts (the transcript header)
HUMAN = {
    'REC-0': ['ran the docker run line', ADMIN_STEP, 'waited for the demo load on MIA\'s setup page'],
    'REC-3': ['conversation one (not shown) asked why the revenue dropped and saved the decision as a note',
              'approved the note on MIA\'s Memory page'],
    'REC-4': list(sr.REC4_HUMAN_STEPS),
}


def _env():
    return dict(os.environ, MIA_REC_RAW=RAW)


def raw(name, suffix):
    return os.path.join(RAW, f'{name}.{suffix}')


def clock(name):
    """Seconds on the recording's clock (its zero is written when the recording starts)."""
    with open(raw(name, 't0'), encoding='utf-8') as f:
        return time.time() - float(f.read())


def log_event(name, event):
    event = dict(event, t=round(clock(name), 3))
    with open(raw(name, 'events.jsonl'), 'a', encoding='utf-8') as f:
        f.write(json.dumps(event, ensure_ascii=False) + '\n')


# --- the human, over HTTP as the panel does -------------------------------------------------------------


class Browser:
    def __init__(self):
        self.jar = CookieJar()
        self.http = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def send(self, method, path, body=None, csrf=True):
        headers = {'Origin': ORIGIN, 'Content-Type': 'application/json'}
        if csrf and any(c.name for c in self.jar):
            headers['X-CSRF-Token'] = self.csrf()
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(ORIGIN + path, data=data, method=method, headers=headers)
        try:
            with self.http.open(req, timeout=60) as r:
                text = r.read()
                return r.status, (json.loads(text) if text[:1] in (b'{', b'[') else text)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode('utf-8', 'replace')

    def csrf(self):
        req = urllib.request.Request(ORIGIN + '/api/auth/status', headers={'Origin': ORIGIN})
        with self.http.open(req, timeout=30) as r:
            return json.loads(r.read())['csrf_token']

    def sign_in(self):
        status, body = self.send('POST', '/api/auth/login', {'password': PASSWORD}, csrf=False)
        assert status == 200, (status, body)


def must(status, body, *ok):
    if status not in ok:
        raise SystemExit(f'record_sessions: unexpected {status}: {body}')
    return body


def admin_setup(name, url):
    b = Browser()
    path = urlsplit(url).path
    must(*b.send('GET', '/api' + path, csrf=False), 200)
    must(*b.send('POST', '/api' + path, {'password': PASSWORD}, csrf=False), 201)
    status, body = b.send('POST', '/api/setup/master-key')
    if status == 200:
        must(*b.send('POST', '/api/setup/master-key/confirm'), 200)
    grant = {'scopes': ['read', 'sync', 'memory', 'configure', 'secrets'], 'projects': None}
    must(*b.send('PUT', '/api/mcp/agent-grant', grant), 200)
    log_event(name, {'kind': 'human', 'text': 'opened MIA\'s setup page: set the password, saved the key '
                                              'backup, allowed this agent'})


def card_lines(form, outcome):
    a = form['action']
    change = a.get('summary') or a.get('title') or f"{a.get('action_type')} {a.get('entity')}"
    lines = [f"MIA · Review · {form['project_name']}", f"{a.get('platform') or a.get('source')}: {change}"]
    for d in a.get('diff') or []:
        lines.append(f"{d.get('field')}: {d.get('before')} → {d.get('after')}")
    lines.append('Approve (password asked again)')
    lines.append(f"Approved · {outcome['status']}")
    return lines


def review(name, url):
    b = Browser()
    b.sign_in()
    path = urlsplit(url).path
    form = must(*b.send('GET', '/api' + path), 200)
    with open(raw(name, 'review.json'), 'w', encoding='utf-8') as f:
        json.dump(form, f, indent=1)
    log_event(name, {'kind': 'human', 'text': 'opened MIA\'s review page and approved with the password again'})
    outcome = must(*b.send('POST', '/api' + path, {'decision': 'approve', 'password': PASSWORD}), 200)
    log_event(name, {'kind': 'card', 'lines': card_lines(form, outcome)})


def reveal_token(name, url):
    """P17.21's single-use reveal page: sign in, read what the agent asked for, create the token with the
    scopes asked (read + propose, all projects) and keep the token shown once in a raw file (never logged)."""
    b = Browser()
    b.sign_in()
    path = urlsplit(url).path
    form = must(*b.send('GET', '/api' + path), 200)
    if form['name'] != REC4_AGENT or sorted(form['scopes']) != ['propose', 'read']:
        raise SystemExit(f'record_sessions: the agent asked for {form["name"]!r} with {form["scopes"]}, not '
                         f'{REC4_AGENT!r} with read + propose')
    issued = must(*b.send('POST', '/api' + path, {'scopes': form['scopes'], 'projects': None}), 200)
    token_file = raw(name, 'token')
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(issued['token'])
    log_event(name, {'kind': 'human', 'text': 'opened MIA\'s token reveal page, created the read + propose '
                                              'token and copied it once'})


def keep_reveal_link(name, url):
    with open(raw(name, 'reveal-url'), 'w', encoding='utf-8') as f:
        f.write(url)


def human_hook():
    event = json.load(sys.stdin)
    name = os.environ['MIA_REC_NAME']
    url = event.get('url') or ''
    path = urlsplit(url).path
    time.sleep(HUMAN_PAUSE)
    if path.startswith('/admin-setup/'):
        admin_setup(name, url)
    elif path.startswith('/review/'):
        review(name, url)
    elif path.startswith('/reveal/'):
        # asked under the setup token, before the admin setup page set the password the reveal page signs in
        # with: the human keeps the link and opens it once the password exists (record, after the setup)
        keep_reveal_link(name, url)
    else:
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'Elicitation', 'action': 'decline'}}))
        return 0
    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'Elicitation', 'action': 'accept'}}))
    return 0


# --- the instance and the client ------------------------------------------------------------------------


def wait_healthy():
    for _ in range(240):
        try:
            with urllib.request.urlopen(ORIGIN + '/healthz', timeout=1) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(0.25)
    raise SystemExit('record_sessions: MIA did not become healthy')


def stop():
    """Remove the recorder's container and its anonymous volumes; refuse any other container named `mia`.

    The removal names the id of the container whose label was checked, never the name: a `mia` someone else
    starts after the check (a MIA install on the same daemon) has another id and is left alone."""
    r = subprocess.run(['docker', 'inspect', '--type', 'container', CONTAINER],
                       capture_output=True, text=True)
    if r.returncode:
        return  # no container of that name
    try:
        found = (json.loads(r.stdout or 'null') or [{}])[0]
        cid, labels = found.get('Id') or '', (found.get('Config') or {}).get('Labels') or {}
    except (ValueError, IndexError, AttributeError, TypeError):
        cid, labels = '', {}
    if labels.get(OWNER_LABEL) != OWNER_VALUE or not cid:
        raise SystemExit(f'record_sessions: a container named {CONTAINER!r} exists that was not started by '
                         f'record_sessions (no {OWNER_LABEL}={OWNER_VALUE} label); it may be a MIA install. '
                         'Nothing was removed: stop it yourself or record on another Docker daemon.')
    subprocess.run(['docker', 'rm', '-fv', cid], capture_output=True)


def bind_container(name):
    """The id of the container named `mia` as a session starts, kept in a raw file: the demo check reads the
    demo from that container, never from whatever holds the name later (another recording may have replaced
    it with a fresh container on a newer image between the session and the check)."""
    path = raw(name, SERVED_BY)
    if os.path.exists(path):
        os.remove(path)
    cid = running_container()
    if not cid:
        raise SystemExit(f'record_sessions: no container named {CONTAINER!r} to run {name} on: record REC-0 or '
                         'run `record_sessions.py instance` first')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(cid)
    return cid


def served_by(name):
    path = raw(name, SERVED_BY)
    cid = ''
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            cid = f.read().strip()
    if not cid:
        raise SystemExit(f'record_sessions: {name} is bound to no container (no raw {name}.{SERVED_BY}); '
                         'nothing was written: record it again')
    return cid


def image_demo(cid):
    """(demo hash, truths version) of the demo inside the image of container `cid`, the one that served the
    session: the data the session ran on, hashed as media.py hashes the work tree's backend/mia/demo. Refused
    when that container is gone (replaced by another recording): its demo can no longer be read."""
    r = subprocess.run(['docker', 'exec', cid, 'python', '-c',
                        'import mia.demo, os; print(os.path.dirname(mia.demo.__file__))'],
                       capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f'record_sessions: the container {cid[:12]} that served the session is gone (another '
                         'recording replaced it?); nothing was written: record the session again')
    where = r.stdout.strip()
    import tempfile
    with tempfile.TemporaryDirectory(dir=RAW) as d:
        os.makedirs(os.path.join(d, 'backend/mia'))
        subprocess.run(['docker', 'cp', f'{cid}:{where}', os.path.join(d, sr.media().DEMO)],
                       capture_output=True, check=True)
        return sr.media().demo_hash(d), sr.media().truths_version(d)


def wait_for_demo(name):
    """REC-0, between its turns: the human watches MIA's setup page until the demo load is done."""
    b = Browser()
    b.sign_in()
    for _ in range(1200):
        demo = must(*b.send('GET', '/api/setup'), 200)['demo']
        if demo['status'] == 'done':
            log_event(name, {'kind': 'human', 'text': 'watched MIA\'s setup page until the demo load was done'})
            return
        if demo['status'] == 'failed':
            raise SystemExit(f'record_sessions: the demo load failed: {demo["error"]}')
        time.sleep(0.5)
    raise SystemExit('record_sessions: the demo load did not finish')


def run_turns(name, server, prompts, between=None):
    cwd = os.path.join(RAW, 'cwd')
    os.makedirs(cwd, exist_ok=True)
    mcp = raw(name, 'mcp.json')
    with open(mcp, 'w', encoding='utf-8') as f:
        json.dump({'mcpServers': {'mia': server}}, f)
    os.chmod(mcp, 0o600)
    hooks = {'hooks': {'Elicitation': [{'hooks': [{'type': 'command', 'command':
                                                  f'python3 {os.path.abspath(__file__)} human'}]}]}}
    session = None
    bind_container(name)
    env = dict(_env(), MIA_REC_NAME=name)
    for n, prompt in enumerate(prompts):
        if n and between:
            between(name)
        cmd = ['claude', '-p', prompt, '--output-format', 'stream-json', '--verbose', '--restricted',
               '--strict-mcp-config', '--mcp-config', mcp, '--settings', json.dumps(hooks),
               '--model', sr.FIXED_MODEL, '--allowedTools', 'mcp__mia', '--permission-mode', 'dontAsk']
        if session:
            cmd += ['--resume', session]
        p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
        with open(raw(name, 'jsonl'), 'a', encoding='utf-8') as out:
            for line in p.stdout:
                if not line.strip():
                    continue
                e = json.loads(line)
                out.write(json.dumps({'t': round(clock(name), 3), 'e': e}) + '\n')
                if e.get('type') == 'system' and e.get('subtype') == 'init':
                    session = e['session_id']
                if e.get('type') == 'result':
                    print(f'{name}: turn {e.get("subtype")}, {e.get("total_cost_usd")} USD', flush=True)
        if p.wait():
            raise SystemExit(f'record_sessions: claude exited {p.returncode} in {name}')
    os.remove(mcp)


def start(name):
    for suffix in ('jsonl', 'events.jsonl', 't0', 'review.json', SERVED_BY):
        if os.path.exists(raw(name, suffix)):
            os.remove(raw(name, suffix))
    with open(raw(name, 't0'), 'w', encoding='utf-8') as f:
        f.write(str(time.time()))


def write_switches(name):
    """REC-4's panel steps after the token: the write master switch and pausing a campaign enabled for the
    demo sandbox (System & security)."""
    b = Browser()
    b.sign_in()
    must(*b.send('PUT', '/api/actions/settings/master-switch', {'on': True}), 200)
    settings = must(*b.send('GET', '/api/actions/settings'), 200)
    with open(raw(name, 'settings.json'), 'w', encoding='utf-8') as f:
        json.dump(settings, f, indent=1)
    platforms = sorted(p['platform'] for p in settings['platforms'] if p['accounts'] and any(
        a.get('action_type') == 'set_status' for a in p['actions']))
    if not platforms:
        raise SystemExit('record_sessions: no demo sandbox ad account offers set_status')
    for platform in platforms:
        must(*b.send('PUT', '/api/actions/settings/enablement',
                     {'platform': platform, 'action_type': 'set_status', 'enabled': True}), 200)
    log_event(name, {'kind': 'human', 'text': 'turned the write master switch on and enabled pausing a '
                                              'campaign for the demo sandbox (System & security)'})


def approve_notes(name, project):
    """REC-3, between its conversations: the owner approves the note conversation one wrote (a decision note
    waits for the owner's review on the project's Memory page)."""
    b = Browser()
    b.sign_in()
    held = must(*b.send('GET', f'/api/projects/{project}/memory/proposals'), 200)['proposals']
    if not held:
        raise SystemExit('record_sessions: conversation one left no note to approve')
    for p in held:
        must(*b.send('POST', f'/api/projects/{project}/memory/proposals/{p["proposal_id"]}/approve', {}), 200)
    log_event(name, {'kind': 'human', 'text': 'approved the decision note on MIA\'s Memory page'})


@contextlib.contextmanager
def recording_lock(name):
    """One recorder per recording at a time: a second `record NAME` while one runs would rewrite NAME's raw
    stream and its container binding under the first one's capture. Refused, never waited for."""
    os.makedirs(RAW, exist_ok=True)
    with open(raw(name, 'lock'), 'w', encoding='utf-8') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit(f'record_sessions: {name} is already being recorded by another record_sessions; '
                             'nothing was written: wait for it to end') from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def capture(name, prompts, server_shown, token, events_first=()):
    # the binding is read with the stream and must be unchanged after the demo check: another recorder that
    # recorded the session again in between bound it to its own container, whose demo is not this stream's
    bound = served_by(name)
    with open(raw(name, 'jsonl'), encoding='utf-8') as f:
        lines = f.readlines()
    events = list(events_first)
    if os.path.exists(raw(name, 'events.jsonl')):
        with open(raw(name, 'events.jsonl'), encoding='utf-8') as f:
            events += [json.loads(x) for x in f if x.strip()]
    if name == 'REC-4':  # the recording ends on the approval card on MIA's page
        card = next(e['t'] for e in events if e['kind'] == 'card')
        lines = [x for x in lines if json.loads(x)['t'] <= card]
    start_at = 0.0 if name == 'REC-0' else None
    first = [e for e in events if e['t'] < (json.loads(lines[0])['t'] if lines else 0)]
    if start_at is None and first:
        start_at = min(e['t'] for e in first)
    t = sr.transcript_from_stream(lines, prompts, start=start_at, events=events)
    demo_hash, truths = sr.media().demo_hash(REPO), sr.media().truths_version(REPO)
    ran_on = image_demo(bound)
    if served_by(name) != bound:
        raise SystemExit(f'record_sessions: {name} was recorded again while this capture ran (its container '
                         'binding changed); nothing was written: record it again')
    if ran_on != (demo_hash, truths):
        raise SystemExit(f'record_sessions: {name} ran on the demo in the {IMAGE} image (hash {ran_on[0]}, '
                         f'truths {ran_on[1]}), not on the work tree\'s (hash {demo_hash}, truths {truths}); '
                         f'nothing was written: rebuild {IMAGE} (docker build -t {IMAGE} .) and record again')
    setup_by = read_setup_by()
    head = {k: t[k] for k in ('format', 'version', 'client', 'model')}
    head.update({
        'name': name,
        'data': DATA,
        # the demo this session ran on: media.py takes the asset's demo hash and truths version from here, so a
        # re-render of an old recording never counts as current after the demo changes
        'demo': {'end': DEMO_END, 'pinned_by': f'setup_step(mode=demo, end={DEMO_END}) in REC-0, like '
                                               f'mia demo --end {DEMO_END}',
                 'hash': demo_hash, 'truths_version': truths},
        'mcp_config': server_shown,
        'token': token,
        'human_steps': HUMAN.get(name, [human_default(setup_by)]),
        'instance': ('its own fresh container, set up by the agent as in REC-0 (admin setup page, demo pinned '
                     f'to {DEMO_END}, the token asked with mcp_token_create and made on the reveal page) before '
                     'this session' if name == 'REC-4' else
                     'fresh container of REC-0' if name == 'REC-0' else instance_text(setup_by)),
        'captured': time.strftime('%Y-%m-%d', time.gmtime()),
        'steps': t['steps'],
    })
    path = os.path.join(REPO, sr.recording(REPO, name)['transcript'])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(head, f, indent=1, ensure_ascii=False)
        f.write('\n')
    print(f'wrote {os.path.relpath(path, REPO)}: {len(head["steps"])} steps')


def read_setup_by():
    path = raw('instance', SETUP_BY)
    if not os.path.exists(path):
        return 'REC-0'
    with open(path, encoding='utf-8') as f:
        return f.read().strip() or 'REC-0'


def write_setup_by(by):
    with open(raw('instance', SETUP_BY), 'w', encoding='utf-8') as f:
        f.write(by)


def human_default(setup_by):
    if setup_by == UNRECORDED_SETUP:
        return ('none in this session (the instance and the agent were set up before it as in REC-0, '
                'not recorded)')
    return 'none in this session (the instance and the agent REC-0 set up)'


def instance_text(setup_by):
    if setup_by == UNRECORDED_SETUP:
        return (f'a fresh container set up by the agent as in REC-0 (admin setup page, demo pinned to '
                f'{DEMO_END}) before this session, not recorded')
    return 'the container REC-0 set up'


def instance():
    """A fresh container set up as REC-0 sets it up (the agent, the admin setup page, the demo pinned to
    DEMO_END), not recorded: for recording REC-1, REC-2, REC-3, REC-5 or REC-6 again without REC-0."""
    os.makedirs(RAW, exist_ok=True)
    stop()
    start(UNRECORDED_SETUP)
    subprocess.run(DOCKER_RUN, capture_output=True, text=True, check=True)
    wait_healthy()
    run_turns(UNRECORDED_SETUP, HELPER_SERVER, PLANS['REC-0'], between=wait_for_demo)
    write_setup_by(UNRECORDED_SETUP)


def running_container():
    r = subprocess.run(['docker', 'inspect', '--type', 'container', CONTAINER], capture_output=True, text=True)
    try:
        return ((json.loads(r.stdout or 'null') or [{}])[0].get('Id') or '') if not r.returncode else ''
    except (ValueError, IndexError, AttributeError, TypeError):
        return ''


def conversation_one_on_this_instance():
    """REC-3's conversation one is reused only when the container running now served it: its note lives in
    that container. A part file left from an earlier instance (before `instance` or a new REC-0) has no note
    on this one for conversation two to approve, so conversation one runs again."""
    if not os.path.exists(raw('REC-3a', 'jsonl')) or not os.path.exists(raw('REC-3a', SERVED_BY)):
        return False
    with open(raw('REC-3a', SERVED_BY), encoding='utf-8') as f:
        bound = f.read().strip()
    return bool(bound) and bound == running_container()


def record(name):
    os.makedirs(RAW, exist_ok=True)
    shown_helper = dict(SHOWN_CONFIG, headersHelper=sr.HELPER)
    helper_token = {'source': 'agent-header', 'scopes': ['read', 'sync', 'memory', 'configure', 'secrets']}
    if name == 'REC-0':
        stop()
        start(name)
        write_setup_by('REC-0')
        r = subprocess.run(DOCKER_RUN, capture_output=True, text=True, check=True)
        shell = {'t': 0.0, 'kind': 'shell', 'cmd': ' '.join(DOCKER_RUN), 'out': [r.stdout.strip()]}
        wait_healthy()
        run_turns(name, HELPER_SERVER, PLANS[name], between=wait_for_demo)
        capture(name, PLANS[name], shown_helper,
                dict(helper_token, scopes=['setup token while setup is open', 'then the setup-preset grant']),
                [shell])
        return
    if name == 'REC-3' and not conversation_one_on_this_instance():
        start('REC-3a')
        run_turns('REC-3a', HELPER_SERVER, PLANS['REC-3a'])
    start(name)
    if name == 'REC-3':
        approve_notes(name, 'prj-saffron-ladder')
    if name == 'REC-4':
        # its own fresh instance (REC-4 pauses a sandbox campaign): set up as in REC-0, not recorded
        stop()
        start('REC-4-setup')
        token_file, link_file = raw('REC-4-setup', 'token'), raw('REC-4-setup', 'reveal-url')
        for leftover in (token_file, link_file):
            if os.path.exists(leftover):
                os.remove(leftover)
        subprocess.run(DOCKER_RUN, capture_output=True, text=True, check=True)
        wait_healthy()
        run_turns('REC-4-setup', HELPER_SERVER, PLANS['REC-4-setup'], between=wait_for_demo)
        if not os.path.exists(link_file):
            raise SystemExit('record_sessions: the setup session asked for no token (no reveal page link)')
        with open(link_file, encoding='utf-8') as f:
            reveal_token('REC-4-setup', f.read().strip())
        os.remove(link_file)
        if not os.path.exists(token_file):
            raise SystemExit('record_sessions: the setup session made no token on the reveal page')
        with open(token_file, encoding='utf-8') as f:
            token = f.read().strip()
        os.remove(token_file)
        start(name)
        write_switches(name)
        server = {'type': 'http', 'url': f'{ORIGIN}/mcp', 'headers': {'Authorization': f'Bearer {token}'}}
        run_turns(name, server, PLANS[name])
        capture(name, PLANS[name],
                dict(SHOWN_CONFIG, headers={'Authorization': 'Bearer <token from the reveal page>'}),
                {'source': sr.REC4_TOKEN_SOURCE, 'scopes': ['read', 'propose'], 'projects': 'all'})
        return
    run_turns(name, HELPER_SERVER, PLANS[name])
    capture(name, PLANS[name], shown_helper, helper_token)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('command', choices=['record', 'human', 'stop', 'capture', 'instance'])
    ap.add_argument('names', nargs='*')
    a = ap.parse_args(argv)
    if a.command == 'human':
        return human_hook()
    if a.command == 'stop':
        stop()
        return 0
    if a.command == 'instance':
        instance()
        return 0
    for name in a.names:
        if name not in sr.RECS:
            ap.error(f'unknown recording {name}')
        with recording_lock(name):
            record(name)
    return 0


if __name__ == '__main__':
    sys.exit(main())
