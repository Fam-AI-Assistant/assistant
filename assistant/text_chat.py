# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A page in this Mac's browser for typing to the assistant. What's typed goes
into the same conversation as what's said, and the answer shows on the page
(and is spoken too, when the voice is on), so it works with no voice at all.

Only this Mac can reach it, but so can any web page open on this Mac. So the
page has to have been asked for by this Mac's own name, and a message, or a
look at what's been said, needs a code the page was given at the start (and a
message the page's own address too). That stops other web pages. It doesn't
stop a program already running in this account.

What it shows comes from the Mac's own record of the last few lines
(signals.said_since), already blanked like the conversation, and only what
was said after the page was opened.
"""
import hmac
import html
import http.server
import json
import secrets
import threading
import time
import urllib.parse

from assistant.vlog import log

LONGEST = 20_000
PAGE = """<!doctype html>
<meta charset="utf-8"><title>Chat with {name}</title>
<style>
  body {{ font: 16px -apple-system, sans-serif; background: #111; color: #eee; max-width: 40em; margin: 2.5em auto;
         padding: 0 1em }}
  h1 {{ font-size: 1.2em }}  p {{ opacity: .6; font-size: .85em }}
  #said {{ border: 1px solid #333; border-radius: 8px; padding: .8em; height: 22em; overflow-y: auto }}
  #said div {{ margin-bottom: .6em; white-space: pre-wrap }}  #said .lost {{ color: #fca5a5 }}
  #said .them {{ color: #9ca3af }}  #said .pending {{ opacity: .5 }}
  #state {{ min-height: 1.3em; opacity: .6; font-size: .85em; margin-top: .4em }}
  form {{ display: flex; gap: .5em; margin-top: .4em }}
  input {{ flex: 1 }}  input, button {{ padding: .6em; border-radius: 6px; border: 1px solid #444; font-size: 1em }}
  input {{ background: #222; color: #eee }}
</style>
<h1 data-who="{name}">Chat with {name}</h1>
<p>{how}</p>
<div id="said" role="log" aria-live="polite"></div>
<div id="state"></div>
<form><input autocomplete="off" autofocus aria-label="Message" placeholder="Type a message"><button>Send</button></form>
<script>
const said = document.querySelector('#said'), box = document.querySelector('input'),
      state = document.querySelector('#state'), code = '{code}',
      who = document.querySelector('h1').dataset.who;
let after = {since}, pending = [], failures = 0;
function line(text, kind) {{
  const d = said.appendChild(document.createElement('div'));
  d.textContent = text;
  d.className = kind;
  said.scrollTop = said.scrollHeight;
  return d;
}}
async function look() {{
  try {{
    const r = await fetch('/said?after=' + after, {{headers: {{'X-Page-Code': code}}, cache: 'no-store'}});
    if (!r.ok) throw new Error(r.status);
    const got = await r.json();
    failures = 0;
    for (const e of got.entries) {{
      after = Math.max(after, e.ts);
      if (!e.from_assistant && pending.length) pending.shift().remove();
      line((e.from_assistant ? who : 'You') + ': ' + e.text, e.from_assistant ? 'reply' : 'them');
    }}
    state.textContent = got.state === 'thinking' ? 'Thinking\u2026' : '';
  }} catch (err) {{
    if (++failures === 5) state.textContent = 'The assistant isn\u2019t answering this page. Reload it once the assistant is running.';
  }}
  setTimeout(look, 1000);
}}
document.querySelector('form').onsubmit = async e => {{
  e.preventDefault();
  const text = box.value.trim();
  if (!text) return;
  const mine = line('You: ' + text, 'them pending');
  pending.push(mine);
  box.value = '';
  const sent = await fetch('/send', {{method: 'POST', body: JSON.stringify({{text}}),
    headers: {{'Content-Type': 'application/json', 'X-Page-Code': code}}}}).catch(() => null);
  if (!sent || !sent.ok) {{
    pending = pending.filter(p => p !== mine);
    mine.className = 'lost';
    mine.textContent += ' (not sent: reload this page)';
  }}
}};
look();
</script>
"""
HOW_VOICE = "It's the same conversation as talking out loud. Answers show here, and are spoken too."
HOW_QUIET = "Answers show here. The voice is off, so nothing is spoken."


class _Handler(http.server.BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *_):
        pass                                  # what's refused is logged below; the rest isn't news

    def _answer(self, status: int, body: str = "", kind: str = "text/plain"):
        data = body.encode()
        self.send_response(status)
        for k, v in (("Content-Type", f"{kind}; charset=utf-8"), ("Content-Length", str(len(data))),
                     ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY"),
                     ("Referrer-Policy", "no-referrer")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _ours(self, header: str, before: str = "") -> bool:
        """The header names this Mac and this port, and nothing else."""
        said = (self.headers.get(header) or "").lower()
        port = self.server.server_port
        return said in (f"{before}127.0.0.1:{port}", f"{before}localhost:{port}")

    def _refuse(self, why: str):
        log(f"[text chat] refused a request: {why}")
        self.close_connection = True
        self._answer(403)

    def do_GET(self):
        if not self._ours("Host"):
            return self._refuse("it was asked for by another name")
        where = urllib.parse.urlsplit(self.path)
        if where.path == "/said":
            return self._said(where.query)
        if self.path != "/":
            return self._answer(404)
        name = html.escape(self.server.assistant_name)
        self._answer(200, PAGE.format(name=name, code=self.server.code, since=repr(round(time.time(), 3)),
                                      how=HOW_VOICE if self.server.voice else HOW_QUIET), "text/html")

    def _said(self, query: str):
        """What's been said since the page's last look. Only with the page's own
        code, which another page can't read or send."""
        code = (self.headers.get("X-Page-Code") or "").encode()
        if not hmac.compare_digest(code, self.server.code.encode()):
            return self._refuse("it didn't have this page's code")
        origin = self.headers.get("Origin")
        if origin is not None and not self._ours("Origin", "http://"):
            return self._refuse("it came from another page")
        after = (urllib.parse.parse_qs(query).get("after") or ["0"])[0]
        try:
            got = self.server.said(after) if self.server.said else {"now": time.time(), "state": "", "entries": []}
            body = json.dumps(got, ensure_ascii=False)
        except Exception as e:                # a page that can't look is no reason to stop
            log(f"[text chat] what was said couldn't be read ({type(e).__name__})")
            return self._answer(503)
        self._answer(200, body, "application/json")

    def do_POST(self):
        code = (self.headers.get("X-Page-Code") or "").encode()
        if not self._ours("Host"):
            return self._refuse("it was asked for by another name")
        if not self._ours("Origin", "http://"):
            return self._refuse("it came from another page")
        if not hmac.compare_digest(code, self.server.code.encode()):
            return self._refuse("it didn't have this page's code")
        if self.path != "/send":
            return self._answer(404)
        size = self.headers.get("Content-Length") or ""
        if not size.isascii() or not size.isdigit() or int(size) > LONGEST:
            self.close_connection = True
            return self._answer(413)
        try:
            text = json.loads(self.rfile.read(int(size)))["text"].strip()
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            text = ""
        if not text:
            return self._answer(400)
        self.server.typed(text)
        self._answer(200)


def start(typed, name: str, port: int, voice: bool = True, said=None):
    """Opens the page. Each message goes to `typed`; `said(after)` gives what's
    been said since then (signals.said_since), for the page to show. `voice`
    says whether answers are also spoken. Returns the server, or None if the
    port is taken: the voice carries on without it."""
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    except OSError as e:
        log(f"[text chat] not started: port {port} can't be used ({type(e).__name__})")
        return None
    server.daemon_threads = True
    server.typed, server.assistant_name, server.code = typed, name, secrets.token_urlsafe(24)
    server.voice, server.said = bool(voice), said
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"[text chat] ready at http://127.0.0.1:{server.server_port}/")
    return server
