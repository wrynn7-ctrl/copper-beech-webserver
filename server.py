#!/usr/bin/env python3
"""Photo booth sign-up server.

Guests fill in a public form; each submission becomes a row in a CSV file.
The photographer signs in at /admin (username, password and a 6-digit code from an
authenticator app) to view, edit and delete rows in a table.

Run "python server.py setup" once to choose the password and link the authenticator app.

Standard library only. See README.md for how to run it with HTTPS.
"""

import base64
import csv
import getpass
import hashlib
import hmac
import html
import io
import json
import os
import re
import secrets
import ssl
import struct
import sys
import threading
import time
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

# BEHIND_PROXY=1: a reverse proxy on this machine (such as Caddy) provides HTTPS and passes
# requests to this server over plain HTTP on the loopback address.
BEHIND_PROXY = os.environ.get("BEHIND_PROXY") == "1"
HOST = os.environ.get("HOST", "127.0.0.1" if BEHIND_PROXY else "0.0.0.0")
PORT = int(os.environ.get("PORT", "8000" if BEHIND_PROXY else "8443"))
HTTP_PORT = os.environ.get("HTTP_PORT")  # optional plain-HTTP port that only redirects to HTTPS
TLS_CERT = os.environ.get("TLS_CERT")
TLS_KEY = os.environ.get("TLS_KEY")
INSECURE_HTTP = os.environ.get("INSECURE_HTTP") == "1"  # local testing only
CSV_PATH = Path(os.environ.get("CSV_PATH", Path(__file__).parent / "data" / "submissions.csv"))
# The sign-in details: a salted scrypt hash of the password (never the password itself) and the
# authenticator app's secret key. Created by "python server.py setup". Never put this file in git.
AUTH_PATH = Path(os.environ.get("AUTH_PATH", CSV_PATH.parent / "admin.json"))

ADMIN_USERNAME = "admin"
MIN_PASSWORD_LENGTH = 12
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}  # about 32 MB of memory per password check

MAX_FORM_BYTES = 64 * 1024
MAX_ADMIN_BYTES = 8 * 1024 * 1024
SESSION_SECONDS = 12 * 60 * 60
LOGIN_ATTEMPTS = 5          # failed logins allowed per address...
LOGIN_WINDOW_SECONDS = 300  # ...within this many seconds

PICTURE_COUNT = 5

# The public form, the admin table and the CSV columns are all generated from this list.
FIELDS = [
    {"name": "name", "label": "Name", "type": "text", "required": True, "max": 200, "autocomplete": "name"},
    {"name": "email", "label": "Email", "type": "email", "required": True, "max": 200, "autocomplete": "email"},
    {"name": "phone", "label": "Phone number", "type": "tel", "required": True, "max": 30, "autocomplete": "tel"},
] + [
    {"name": f"picture_{n}", "label": f"Picture # {n}", "type": "text", "required": False, "max": 20, "picture": True}
    for n in range(1, PICTURE_COUNT + 1)
]

FIELD_NAMES = [f["name"] for f in FIELDS]
CSV_COLUMNS = ["id", "submitted_at"] + FIELD_NAMES

USE_TLS = bool(TLS_CERT and TLS_KEY) and not BEHIND_PROXY
VISITORS_USE_HTTPS = USE_TLS or BEHIND_PROXY

# --------------------------------------------------------------------------- CSV storage

_csv_lock = threading.Lock()
_FORMULA_CHARS = "=+-@\t\r"


def _csv_escape(value):
    """Stop spreadsheet apps from treating a value as a formula."""
    return "'" + value if value and value[0] in _FORMULA_CHARS else value


def _csv_unescape(value):
    if len(value) > 1 and value[0] == "'" and value[1] in _FORMULA_CHARS:
        return value[1:]
    return value


def _load_rows():
    """Read every row. Call with _csv_lock held."""
    if not CSV_PATH.exists():
        return []
    with CSV_PATH.open(newline="", encoding="utf-8") as fh:
        rows = [{c: _csv_unescape(r.get(c) or "") for c in CSV_COLUMNS} for r in csv.DictReader(fh)]
    next_id = max((int(r["id"]) for r in rows if r["id"].isdigit()), default=0) + 1
    for r in rows:
        if not r["id"].isdigit():
            r["id"] = str(next_id)
            next_id += 1
    return rows


def _write_rows(rows):
    """Replace the CSV file atomically. Call with _csv_lock held."""
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CSV_PATH.with_name(CSV_PATH.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in rows:
            writer.writerow({c: r[c] if c == "id" else _csv_escape(r[c]) for c in CSV_COLUMNS})
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, CSV_PATH)


def load_rows():
    with _csv_lock:
        return _load_rows()


def add_row(values):
    with _csv_lock:
        rows = _load_rows()
        row = {
            "id": str(max((int(r["id"]) for r in rows), default=0) + 1),
            "submitted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        row.update(values)
        rows.append(row)
        _write_rows(rows)


def apply_edits(updates, deletes):
    """updates: {row id: {field: value}}; deletes: set of row ids. Rows not mentioned are kept."""
    with _csv_lock:
        rows = [r for r in _load_rows() if r["id"] not in deletes]
        for r in rows:
            r.update(updates.get(r["id"], {}))
        _write_rows(rows)


def csv_bytes():
    with _csv_lock:
        _load_rows()  # make sure the file exists in the current format
        return CSV_PATH.read_bytes() if CSV_PATH.exists() else (",".join(CSV_COLUMNS) + "\r\n").encode()


# --------------------------------------------------------------------------- validation

def clean(value, max_len=None):
    value = " ".join(value.split())  # trims, and removes line breaks and tabs
    return value[:max_len] if max_len else value


def validate_submission(form):
    """Return (cleaned values, list of error messages) for a public form submission."""
    values, errors = {}, []
    for f in FIELDS:
        value = clean(form.get(f["name"], [""])[0])
        values[f["name"]] = value
        label = f["label"]
        if f["required"] and not value:
            errors.append(f"{label} is required.")
        elif len(value) > f["max"]:
            errors.append(f"{label} must be at most {f['max']} characters.")
        elif f["name"] == "email" and value and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            errors.append("Email must be a valid email address.")
        elif f["name"] == "phone" and value and not (
            re.fullmatch(r"[0-9+()\-. x]+", value) and sum(c.isdigit() for c in value) >= 7
        ):
            errors.append("Phone number must be a valid phone number.")
    return values, errors


# --------------------------------------------------------------------------- sign-in details

def hash_password(password, salt, params):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=params["n"], r=params["r"], p=params["p"],
                          maxmem=256 * 1024 * 1024, dklen=32)


def totp_code(secret_b32, counter):
    """The 6-digit code an authenticator app shows for a 30-second time step (RFC 6238)."""
    digest = hmac.new(base64.b32decode(secret_b32), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 1000000:06d}"


def matching_totp_step(secret_b32, code, now=None):
    """Return the time step the code belongs to (this one, or one either side), or None."""
    code = re.sub(r"\s", "", code)
    if not re.fullmatch(r"\d{6}", code):
        return None
    current = int((time.time() if now is None else now) // 30)
    found = None
    for step in (current - 1, current, current + 1):
        if hmac.compare_digest(totp_code(secret_b32, step), code):
            found = step
    return found


def load_auth():
    """Return the saved sign-in details, or None if setup has not been run."""
    try:
        auth = json.loads(AUTH_PATH.read_text(encoding="utf-8"))
        base64.b32decode(auth["totp_secret"])
        bytes.fromhex(auth["salt"]), bytes.fromhex(auth["password_hash"])
        {k: int(auth["scrypt"][k]) for k in ("n", "r", "p")}
        return auth
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_auth(password, totp_secret):
    salt = secrets.token_bytes(16)
    auth = {
        "username": ADMIN_USERNAME,
        "scrypt": SCRYPT,
        "salt": salt.hex(),
        "password_hash": hash_password(password, salt, SCRYPT).hex(),
        "totp_secret": totp_secret,
    }
    AUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = AUTH_PATH.with_name(AUTH_PATH.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(auth, fh, indent=2)
    os.replace(tmp, AUTH_PATH)


_auth = None           # loaded in main()
_last_totp_step = 0    # each code is accepted once, so a code seen over a shoulder cannot be reused
_totp_lock = threading.Lock()


def check_login(username, password, code):
    """True only if the username, the password and the authenticator code are all right."""
    global _last_totp_step
    salt = bytes.fromhex(_auth["salt"])
    hashed = hash_password(password, salt, _auth["scrypt"])  # always done, so timing reveals nothing
    ok = hmac.compare_digest(username.strip().lower().encode("utf-8"), ADMIN_USERNAME.encode("utf-8"))
    ok = hmac.compare_digest(hashed, bytes.fromhex(_auth["password_hash"])) and ok
    step = matching_totp_step(_auth["totp_secret"], code)
    if not ok or step is None:
        return False
    with _totp_lock:
        if step <= _last_totp_step:
            return False
        _last_totp_step = step
    return True


def _ask(prompt, hidden=False):
    if hidden and sys.stdin.isatty():
        return getpass.getpass(prompt)
    print(prompt, end="", flush=True)
    line = sys.stdin.readline()
    if not line:
        sys.exit("\nSetup was cancelled. Nothing was changed.")
    return line.rstrip("\r\n")


def run_setup():
    """Choose the password and link an authenticator app. Run on the server itself."""
    print("Photo booth server: sign-in setup")
    print("=================================")
    if load_auth():
        print("Sign-in is already set up. Continuing replaces the password AND the authenticator link.")
        if _ask("Type YES to continue: ").strip().upper() != "YES":
            sys.exit("Nothing was changed.")
    print(f"\nThe username is: {ADMIN_USERNAME}")
    print(f"\nStep 1 of 2. Choose a password of at least {MIN_PASSWORD_LENGTH} characters.")
    print("(Nothing shows on screen while you type it. That is normal.)")
    while True:
        password = _ask("Password: ", hidden=True)
        if len(password) < MIN_PASSWORD_LENGTH:
            print(f"That is shorter than {MIN_PASSWORD_LENGTH} characters. Try a longer one, such as a few words.")
        elif _ask("Type it again: ", hidden=True) != password:
            print("Those did not match. Try again.")
        else:
            break

    secret = base64.b32encode(secrets.token_bytes(20)).decode("ascii")
    spaced = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
    print("\nStep 2 of 2. Link an authenticator app on your phone")
    print("(Google Authenticator, Microsoft Authenticator, Authy, 1Password...).")
    print("In the app, add an account and choose to enter a setup key by hand:")
    print("    Account name:  Photo booth admin")
    print(f"    Key:           {spaced}")
    print("    Type of key:   Time based")
    print("Spaces and capital letters in the key do not matter.")
    while True:
        code = _ask("\nNow type the 6-digit code the app shows: ")
        if matching_totp_step(secret, code) is not None:
            break
        print("That code did not match. Check the key was typed correctly and that this computer's")
        print("clock is right, then type the newest code.")

    save_auth(password, secret)
    old = Path(__file__).parent / "password.txt"
    if old.exists():
        old.unlink()
        print("\nRemoved the old password.txt, which is no longer used.")
    print(f"\nDone. Saved to {AUTH_PATH}")
    print("That file holds a scrambled (hashed) copy of the password, not the password itself, plus the")
    print("authenticator key. It stays on this computer. Do not copy it anywhere or put it on GitHub.")
    print('If you forget the password or lose the phone, run setup again on this computer.')


# --------------------------------------------------------------------------- admin sessions

_sessions = {}        # token -> {"expires": float, "csrf": str}
_login_failures = {}  # client address -> [timestamps]
_auth_lock = threading.Lock()


def create_session():
    token = secrets.token_urlsafe(32)
    with _auth_lock:
        now = time.time()
        for t in [t for t, s in _sessions.items() if s["expires"] < now]:
            del _sessions[t]
        _sessions[token] = {"expires": now + SESSION_SECONDS, "csrf": secrets.token_urlsafe(32)}
    return token


def get_session(token):
    with _auth_lock:
        session = _sessions.get(token or "")
        if session and session["expires"] > time.time():
            return session
    return None


def login_blocked(address):
    with _auth_lock:
        recent = [t for t in _login_failures.get(address, []) if t > time.time() - LOGIN_WINDOW_SECONDS]
        _login_failures[address] = recent
        return len(recent) >= LOGIN_ATTEMPTS


def record_login_failure(address):
    with _auth_lock:
        _login_failures.setdefault(address, []).append(time.time())


# --------------------------------------------------------------------------- pages

CSS = """
:root { color-scheme: light dark; }
body { font-family: system-ui, sans-serif; line-height: 1.5; margin: 0; background: Canvas; color: CanvasText; }
main { max-width: 34rem; margin: 0 auto; padding: 2.5rem 1.25rem; }
main.wide { max-width: none; }
h1 { font-size: 1.6rem; margin: 0 0 1rem; }
label { display: block; font-weight: 600; margin: 1rem 0 .3rem; }
input { width: 100%; box-sizing: border-box; padding: .6rem .7rem; font: inherit;
        border: 1px solid #8a8a8a; border-radius: 6px; background: Field; color: FieldText; }
fieldset { border: 0; padding: 0; margin: 1.5rem 0 0; }
legend { font-weight: 600; padding: 0; }
.hint { margin: .1rem 0 .5rem; font-size: .9rem; opacity: .75; }
.pictures { display: grid; grid-template-columns: repeat(5, 1fr); gap: .5rem; }
@media (max-width: 30rem) { .pictures { grid-template-columns: repeat(2, 1fr); } }
button, .button { display: inline-block; padding: .6rem 1.3rem; font: inherit; font-weight: 600; color: #fff;
        background: #7a3b1e; border: 0; border-radius: 6px; cursor: pointer; text-decoration: none; }
button:hover, .button:hover { background: #5f2d16; }
button.plain, .button.plain { background: transparent; color: inherit; border: 1px solid #8a8a8a; }
form.stack button { margin-top: 1.5rem; }
.errors, .notice { border-left: 4px solid #c0392b; padding: .5rem 1rem; margin-bottom: 1rem; }
.notice { border-color: #2e8b57; }
.errors ul { margin: .25rem 0; padding-left: 1.2rem; }
.req { color: #c0392b; }
.toolbar { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; margin-bottom: 1rem; }
.toolbar input { width: 16rem; }
.toolbar .spacer { flex: 1; }
.table-wrap { overflow-x: auto; border: 1px solid #8a8a8a; border-radius: 6px; }
table { border-collapse: collapse; font-size: .9rem; }
th, td { padding: .3rem .35rem; text-align: left; white-space: nowrap; border-bottom: 1px solid #8a8a8a55; }
th { position: sticky; top: 0; background: Canvas; }
td input[type=text] { padding: .3rem .4rem; border-radius: 4px; min-width: 9rem; }
td.pic input[type=text] { min-width: 5rem; width: 5rem; }
td input[type=checkbox] { width: auto; }
tr.deleting td { opacity: .45; }
.thanks { text-align: center; }
.tree { width: 11rem; max-width: 60%; height: auto; margin-bottom: 1rem; }
"""


def page(title, body, wide=False, script=False):
    script_tag = '<script src="/static/admin.js" defer></script>' if script else ""
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n<style>{CSS}</style>\n{script_tag}\n</head>\n<body>\n"
        f'<main class="{"wide" if wide else ""}">\n{body}\n</main>\n</body>\n</html>\n'
    )


def esc(value):
    return html.escape(value, quote=True)


def render_form(values=None, errors=None):
    values = values or {}
    parts = ["<h1>Photo booth sign-up</h1>"]
    if errors:
        items = "".join(f"<li>{esc(e)}</li>" for e in errors)
        parts.append(f'<div class="errors" role="alert">Please fix the following:<ul>{items}</ul></div>')
    parts.append('<form class="stack" method="post" action="/submit">')
    for f in (f for f in FIELDS if not f.get("picture")):
        name = f["name"]
        star = ' <span class="req" aria-hidden="true">*</span>' if f["required"] else ""
        parts.append(f'<label for="{name}">{esc(f["label"])}{star}</label>')
        parts.append(
            f'<input type="{f["type"]}" id="{name}" name="{name}" maxlength="{f["max"]}" '
            f'autocomplete="{f["autocomplete"]}" value="{esc(values.get(name, ""))}"'
            f'{" required" if f["required"] else ""}>'
        )
    parts.append("<fieldset><legend>Picture numbers</legend>")
    parts.append(f'<p class="hint">Enter the number of each picture you are in (up to {PICTURE_COUNT}).</p>')
    parts.append('<div class="pictures">')
    for f in (f for f in FIELDS if f.get("picture")):
        name = f["name"]
        parts.append(
            f'<input type="text" name="{name}" maxlength="{f["max"]}" aria-label="{esc(f["label"])}" '
            f'autocomplete="off" value="{esc(values.get(name, ""))}">'
        )
    parts.append("</div></fieldset>")
    parts.append('<button type="submit">Submit</button>\n</form>')
    return page("Photo booth sign-up", "\n".join(parts))


TREE_SVG = """
<svg class="tree" viewBox="0 0 200 250" role="img" aria-label="Christmas tree">
  <rect x="88" y="205" width="24" height="32" rx="3" fill="#7a4a24"/>
  <polygon points="100,95 30,210 170,210" fill="#1f6b3a"/>
  <polygon points="100,60 45,155 155,155" fill="#27804a"/>
  <polygon points="100,28 62,105 138,105" fill="#2f9658"/>
  <polygon points="100,6 105.3,20.7 120.9,21.2 108.6,30.8 112.9,45.8 100,37 87.1,45.8 91.4,30.8 79.1,21.2 94.7,20.7"
           fill="#f5c542"/>
  <circle cx="88" cy="82" r="6" fill="#d63a3a"/>
  <circle cx="114" cy="92" r="6" fill="#f5c542"/>
  <circle cx="76" cy="132" r="7" fill="#f5c542"/>
  <circle cx="104" cy="125" r="7" fill="#d63a3a"/>
  <circle cx="130" cy="140" r="7" fill="#4a90d9"/>
  <circle cx="62" cy="186" r="8" fill="#d63a3a"/>
  <circle cx="96" cy="178" r="8" fill="#4a90d9"/>
  <circle cx="126" cy="190" r="8" fill="#f5c542"/>
  <circle cx="150" cy="196" r="6" fill="#d63a3a"/>
</svg>
"""


def render_thanks():
    return page(
        "Thank you",
        f'<div class="thanks">{TREE_SVG}<h1>Thank you for your donation,<br>Happy Holidays!</h1>\n'
        '<p><a href="/">Submit another response</a></p></div>',
    )


def render_login(error=None):
    parts = ["<h1>Photographer sign-in</h1>"]
    if error:
        parts.append(f'<div class="errors" role="alert">{esc(error)}</div>')
    parts.append(
        '<form class="stack" method="post" action="/admin/login">'
        '<label for="username">Username</label>'
        '<input type="text" id="username" name="username" autocomplete="username" autocapitalize="none" '
        'spellcheck="false" maxlength="50" required autofocus>'
        '<label for="password">Password</label>'
        '<input type="password" id="password" name="password" autocomplete="current-password" required>'
        '<label for="code">6-digit code from your authenticator app</label>'
        '<input type="text" id="code" name="code" inputmode="numeric" pattern="[0-9 ]*" maxlength="7" '
        'autocomplete="one-time-code" required>'
        '<button type="submit">Sign in</button></form>'
    )
    return page("Photographer sign-in", "\n".join(parts))


def render_admin(rows, csrf, saved=False):
    csrf_input = f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
    parts = [f"<h1>Submissions ({len(rows)})</h1>"]
    if saved:
        parts.append('<div class="notice" role="status">Changes saved.</div>')
    parts.append(
        '<div class="toolbar">'
        '<input type="search" id="filter" placeholder="Search, e.g. a picture #" aria-label="Search rows">'
        '<button type="submit" form="table-form">Save changes</button>'
        '<a class="button plain" href="/admin/export.csv">Download CSV</a>'
        '<span class="spacer"></span>'
        f'<form method="post" action="/admin/logout">{csrf_input}<button class="plain">Sign out</button></form>'
        "</div>"
    )
    parts.append(f'<form id="table-form" method="post" action="/admin/save">{csrf_input}')
    head = "".join(f"<th>{esc(f['label'])}</th>" for f in FIELDS)
    parts.append(f'<div class="table-wrap"><table><thead><tr><th>ID</th><th>Submitted (UTC)</th>{head}'
                 "<th>Delete</th></tr></thead><tbody>")
    for r in rows:
        rid = esc(r["id"])
        cells = [f"<td>{rid}</td>", f"<td>{esc(r['submitted_at'][:16].replace('T', ' '))}</td>"]
        for f in FIELDS:
            cls = "pic" if f.get("picture") else ""
            cells.append(
                f'<td class="{cls}"><input type="text" name="r{rid}.{f["name"]}" maxlength="{f["max"]}" '
                f'aria-label="{esc(f["label"])}" value="{esc(r[f["name"]])}"></td>'
            )
        cells.append(f'<td><input type="checkbox" name="delete" value="{rid}" aria-label="Delete row {rid}"></td>')
        parts.append(f"<tr>{''.join(cells)}</tr>")
    if not rows:
        parts.append(f'<tr><td colspan="{len(FIELDS) + 3}">No submissions yet.</td></tr>')
    parts.append("</tbody></table></div></form>")
    return page("Submissions", "\n".join(parts), wide=True, script=True)


ADMIN_JS = """
const form = document.getElementById('table-form');
const filter = document.getElementById('filter');
let dirty = false;

filter.addEventListener('input', () => {
  const q = filter.value.trim().toLowerCase();
  for (const tr of form.querySelectorAll('tbody tr')) {
    // Match on the editable values only, so a picture # like 202 does not match the date on every row.
    const text = Array.from(tr.querySelectorAll('input[type=text]'), i => i.value).join(' ').toLowerCase();
    tr.hidden = q !== '' && !text.includes(q);
  }
});

form.addEventListener('input', () => { dirty = true; });
form.addEventListener('change', (e) => {
  if (e.target.name === 'delete') e.target.closest('tr').classList.toggle('deleting', e.target.checked);
});
form.addEventListener('submit', (e) => {
  const n = form.querySelectorAll('input[name=delete]:checked').length;
  if (n && !confirm('Permanently delete ' + n + ' row' + (n > 1 ? 's' : '') + '?')) { e.preventDefault(); return; }
  dirty = false;
});
window.addEventListener('beforeunload', (e) => { if (dirty) e.preventDefault(); });
"""


# --------------------------------------------------------------------------- HTTP handling

class Handler(BaseHTTPRequestHandler):
    timeout = 30  # seconds a connection may sit idle, including during the TLS handshake
    server_version = "PhotoBooth"
    sys_version = ""

    # -- helpers

    def address_string(self):
        """The visitor's address. Behind the proxy, that is the last address the proxy recorded."""
        forwarded = self.headers.get("X-Forwarded-For") if BEHIND_PROXY and hasattr(self, "headers") else None
        if forwarded:
            return forwarded.split(",")[-1].strip()
        return self.client_address[0]

    def _send(self, status, data, content_type="text/html; charset=utf-8", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        if VISITORS_USE_HTTPS:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        if self.path.startswith("/admin"):
            self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _html(self, status, text, headers=()):
        self._send(status, text.encode("utf-8"), headers=headers)

    def _redirect(self, location, headers=()):
        self._send(303, b"", headers=(("Location", location), *headers))

    def _read_form(self, limit):
        """Return the parsed POST body, or None after sending an error response."""
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.send_error(411)
            return None
        if length < 0 or length > limit:
            self.send_error(413)
            return None
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        return parse_qs(body, keep_blank_values=True)

    def _session_cookie(self, token, max_age):
        return ("Set-Cookie", f"session={token}; Path=/admin; HttpOnly; SameSite=Strict; Max-Age={max_age}"
                              f"{'; Secure' if VISITORS_USE_HTTPS else ''}")

    def _session(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            return None
        return get_session(cookie["session"].value if "session" in cookie else None)

    # -- routes

    def do_GET(self):
        path, _, query = self.path.partition("?")
        if path == "/":
            self._html(200, render_form())
        elif path == "/thanks":
            self._html(200, render_thanks())
        elif path == "/static/admin.js":
            self._send(200, ADMIN_JS.encode("utf-8"), "text/javascript; charset=utf-8")
        elif path == "/admin":
            session = self._session()
            if session:
                self._html(200, render_admin(load_rows(), session["csrf"], saved=query == "saved=1"))
            else:
                self._html(200, render_login())
        elif path == "/admin/export.csv":
            if self._session():
                self._send(200, csv_bytes(), "text/csv; charset=utf-8",
                           headers=[("Content-Disposition", 'attachment; filename="submissions.csv"')])
            else:
                self._redirect("/admin")
        else:
            self.send_error(404)

    do_HEAD = do_GET

    def do_POST(self):
        path = self.path.partition("?")[0]
        if path == "/submit":
            self._post_submit()
        elif path == "/admin/login":
            self._post_login()
        elif path in ("/admin/save", "/admin/logout"):
            session = self._session()
            if not session:
                self._redirect("/admin")
                return
            form = self._read_form(MAX_ADMIN_BYTES)
            if form is None:
                return
            if not hmac.compare_digest(form.get("csrf", [""])[0].encode(), session["csrf"].encode()):
                self.send_error(403)
                return
            if path == "/admin/save":
                self._post_save(form)
            else:
                session["expires"] = 0
                self._redirect("/admin", headers=[self._session_cookie("", 0)])
        else:
            self.send_error(404)

    def _post_submit(self):
        form = self._read_form(MAX_FORM_BYTES)
        if form is None:
            return
        values, errors = validate_submission(form)
        if errors:
            self._html(400, render_form(values, errors))
            return
        add_row(values)
        self._redirect("/thanks")  # so that reloading the page does not submit the form again

    def _post_login(self):
        address = self.address_string()
        if login_blocked(address):
            self._html(429, render_login("Too many failed attempts. Wait a few minutes and try again."))
            return
        form = self._read_form(MAX_FORM_BYTES)
        if form is None:
            return
        username, password, code = (form.get(k, [""])[0] for k in ("username", "password", "code"))
        if check_login(username, password[:1000], code):
            self._redirect("/admin", headers=[self._session_cookie(create_session(), SESSION_SECONDS)])
        else:
            record_login_failure(address)
            # One message for every kind of mistake, so a guesser cannot tell which part was wrong.
            self._html(401, render_login("That username, password or code is not right. "
                                         "Codes change every 30 seconds and each works once."))

    def _post_save(self, form):
        limits = {f["name"]: f["max"] for f in FIELDS}
        updates = {}
        for key, vals in form.items():
            match = re.fullmatch(r"r(\d+)\.(\w+)", key)
            if match and match.group(2) in limits:
                rid, field = match.groups()
                updates.setdefault(rid, {})[field] = clean(vals[0], limits[field])
        apply_edits(updates, set(form.get("delete", [])))
        self._redirect("/admin?saved=1")


class RedirectHandler(BaseHTTPRequestHandler):
    """Plain-HTTP listener: sends every request to the HTTPS site."""
    timeout = 30
    server_version = "PhotoBooth"
    sys_version = ""

    def do_GET(self):
        host = self.headers.get("Host", "").rsplit(":", 1)[0]
        if not re.fullmatch(r"[A-Za-z0-9.\-]+", host):
            self.send_error(400)
            return
        port = "" if PORT == 443 else f":{PORT}"
        self.send_response(308)
        self.send_header("Location", f"https://{host}{port}{self.path}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_HEAD = do_POST = do_GET


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Failed handshakes and dropped connections are routine on a public server.
        if isinstance(sys.exc_info()[1], (ssl.SSLError, OSError)):
            return
        super().handle_error(request, client_address)


def main():
    global _auth

    if sys.argv[1:] == ["setup"]:
        run_setup()
        return
    if BEHIND_PROXY and HOST not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("With BEHIND_PROXY=1 the server must listen on 127.0.0.1, so visitors can only reach it "
                 "through the proxy. Remove the HOST setting.")
    if not VISITORS_USE_HTTPS and not INSECURE_HTTP:
        sys.exit(
            "HTTPS is required: either set BEHIND_PROXY=1 and run Caddy in front of this server, or set\n"
            "TLS_CERT and TLS_KEY to your certificate and private key files. See README.md.\n"
            "(For local testing only, INSECURE_HTTP=1 runs without HTTPS.)"
        )
    _auth = load_auth()
    if not _auth:
        sys.exit(f"Sign-in has not been set up yet (no usable {AUTH_PATH}).\n"
                 "Run this first, on this computer:  python server.py setup")

    server = Server((HOST, PORT), Handler)
    if USE_TLS:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(TLS_CERT, TLS_KEY)
        # Handshake in the per-connection thread, so one slow client cannot stall the server.
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    elif BEHIND_PROXY:
        print("Expecting a reverse proxy (such as Caddy) to provide HTTPS and forward requests here.")
    else:
        print("WARNING: running without HTTPS (INSECURE_HTTP=1). Do not use this on a public network.")

    if HTTP_PORT and USE_TLS:
        redirector = Server((HOST, int(HTTP_PORT)), RedirectHandler)
        threading.Thread(target=redirector.serve_forever, daemon=True).start()
        print(f"Redirecting http://{HOST}:{HTTP_PORT} to HTTPS")

    scheme = "https" if USE_TLS else "http"
    print(f"Serving on {scheme}://{HOST}:{PORT}  (admin at /admin, saving to {CSV_PATH})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
