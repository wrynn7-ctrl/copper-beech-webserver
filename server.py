#!/usr/bin/env python3
"""Photo booth sign-up server.

Guests fill in a public form; each submission becomes a row in a CSV file.
The photographer signs in at /admin to view, edit and delete rows in a table.

Standard library only. See README.md for how to run it with HTTPS.
"""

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
import shutil
import ssl
import sys
import threading
import time
from datetime import datetime, timezone
from email.utils import formataddr
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote

# BEHIND_PROXY=1: a reverse proxy on this machine (such as Caddy) provides HTTPS and passes
# requests to this server over plain HTTP on the loopback address.
BEHIND_PROXY = os.environ.get("BEHIND_PROXY") == "1"
# How many proxies a request passes through before it gets here. Each one adds the address it
# received the request from to X-Forwarded-For, so the visitor is that many entries from the end.
# 1 = one Caddy on this machine. 2 = Caddy on the host PC, then Caddy in the VM.
PROXY_HOPS = max(1, int(os.environ.get("PROXY_HOPS", "1")))
HOST = os.environ.get("HOST", "127.0.0.1" if BEHIND_PROXY else "0.0.0.0")
PORT = int(os.environ.get("PORT", "8000" if BEHIND_PROXY else "8443"))
HTTP_PORT = os.environ.get("HTTP_PORT")  # optional plain-HTTP port that only redirects to HTTPS
TLS_CERT = os.environ.get("TLS_CERT")
TLS_KEY = os.environ.get("TLS_KEY")
INSECURE_HTTP = os.environ.get("INSECURE_HTTP") == "1"  # local testing only
# Holds a salted hash of the admin password, never the password itself. Kept out of git (data/ is ignored).
PASSWORD_FILE = Path(os.environ.get("PASSWORD_FILE", Path(__file__).parent / "data" / "admin_password.hash"))
# Folder of finished pictures shown to the photographer at /admin/photos. Nothing is shown if unset.
PHOTOS_DIR = os.environ.get("PHOTOS_DIR")
# The guests' download page. It shows the full-size pictures in FULL_PHOTOS_DIR behind its own
# password, whose hash is kept in GUEST_PASSWORD_FILE (also in data/, so also out of git).
GUEST_PATH = "/merrychristmas"
FULL_PHOTOS_DIR = os.environ.get("FULL_PHOTOS_DIR")
GUEST_PASSWORD_FILE = Path(
    os.environ.get("GUEST_PASSWORD_FILE", Path(__file__).parent / "data" / "guest_password.hash"))
PHOTO_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
               ".gif": "image/gif", ".webp": "image/webp"}
CSV_PATH = Path(os.environ.get("CSV_PATH", Path(__file__).parent / "data" / "submissions.csv"))

MAX_FORM_BYTES = 64 * 1024
MAX_ADMIN_BYTES = 8 * 1024 * 1024
SESSION_SECONDS = 12 * 60 * 60
LOGIN_ATTEMPTS = 5          # failed logins allowed per address...
GUEST_LOGIN_ATTEMPTS = 20   # more for guests: a whole household or venue can share one address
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

# How many times each picture's Download button has been pressed: {"file name": count}.
# Only the totals are kept; nothing about who pressed it.
DOWNLOADS_PATH = Path(os.environ.get("DOWNLOADS_PATH", CSV_PATH.parent / "download_counts.json"))
_downloads_lock = threading.Lock()


def download_counts():
    try:
        counts = json.loads(DOWNLOADS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return counts if isinstance(counts, dict) else {}


def count_download(name):
    with _downloads_lock:
        counts = download_counts()
        counts[name] = int(counts.get(name, 0)) + 1
        DOWNLOADS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = DOWNLOADS_PATH.with_name(DOWNLOADS_PATH.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(counts, fh, indent=1, sort_keys=True)
        os.replace(tmp, DOWNLOADS_PATH)


def count_label(n):
    return "Not downloaded yet" if not n else "Downloaded once" if n == 1 else f"Downloaded {n} times"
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


# --------------------------------------------------------------------------- photos

def list_photos(directory):
    """Names of the picture files in a folder, in natural order. None if the folder is unavailable."""
    if not directory:
        return None
    try:
        names = [e.name for e in os.scandir(directory)
                 if e.is_file() and os.path.splitext(e.name)[1].lower() in PHOTO_TYPES]
    except OSError:
        return None
    return sorted(names, key=lambda n: [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", n)])


# --------------------------------------------------------------------------- mailing list

def mailing_list_title():
    return f"{datetime.now().year} - Santa Picture Mailing List"


def mailing_list(rows):
    """One (name, email) per email address, sorted by name. Rows without an email are left out."""
    seen = {}
    for r in rows:
        address = r["email"].strip()
        if address and address.lower() not in seen:
            seen[address.lower()] = (r["name"].strip(), address)
    return sorted(seen.values(), key=lambda entry: (entry[0].lower(), entry[1].lower()))


def mailing_list_csv(entries):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(["Name", "Email"])
    for name, address in entries:
        writer.writerow([_csv_escape(name), _csv_escape(address)])
    return ("\ufeff" + out.getvalue()).encode("utf-8")  # the mark at the start makes Excel read accents correctly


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


# --------------------------------------------------------------------------- admin password

MIN_PASSWORD_LENGTH = 10
MIN_GUEST_PASSWORD_LENGTH = 8
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1


def _scrypt(password, salt, n, r, p):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=64 * 1024 * 1024)


def save_password(password, path=None):
    """Store a salted scrypt hash of the password. The password itself is not kept anywhere."""
    path = path or PASSWORD_FILE
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    line = f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(line)
    os.replace(tmp, path)


def check_password(password, path=None):
    """True if the password matches the stored hash. Reads the file each time, so a new password
    set with 'server.py set-password' works without restarting the server."""
    try:
        scheme, n, r, p, salt, digest = (path or PASSWORD_FILE).read_text(encoding="utf-8").strip().split("$")
        if scheme != "scrypt":
            return False
        candidate = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
        return hmac.compare_digest(candidate, bytes.fromhex(digest))
    except (OSError, ValueError):
        return False


def set_password_command(guest=False):
    """Ask for a new password on the console and save its hash."""
    path = GUEST_PASSWORD_FILE if guest else PASSWORD_FILE
    minimum = MIN_GUEST_PASSWORD_LENGTH if guest else MIN_PASSWORD_LENGTH
    if guest:
        print(f"Set the password guests use for the {GUEST_PATH} page (at least {minimum} characters).")
        print("This is the password you hand out, so make it different from the photographer's.")
    else:
        print(f"Set the photographer's password for the /admin page (at least {minimum} characters).")
    print("Nothing appears on screen while you type.")
    while True:
        password = getpass.getpass("New password: ")
        if len(password) < minimum:
            print(f"Too short. Use at least {minimum} characters.")
            continue
        if getpass.getpass("Type it again: ") != password:
            print("Those did not match. Try again.")
            continue
        break
    if check_password(password, PASSWORD_FILE if guest else GUEST_PASSWORD_FILE):
        other = "photographer's" if guest else "guests'"
        sys.exit(f"That is the same as the {other} password. Nothing was changed; choose a different one.")
    save_password(password, path)
    print(f"Password saved (as a hash) in {path}")


# --------------------------------------------------------------------------- sessions

_sessions = {}        # token -> {"kind": "admin" or "guest", "expires": float, "csrf": str}
_login_failures = {}  # "kind:client address" -> [timestamps]
_auth_lock = threading.Lock()


def create_session(kind="admin"):
    token = secrets.token_urlsafe(32)
    with _auth_lock:
        now = time.time()
        for t in [t for t, s in _sessions.items() if s["expires"] < now]:
            del _sessions[t]
        _sessions[token] = {"kind": kind, "expires": now + SESSION_SECONDS, "csrf": secrets.token_urlsafe(32)}
    return token


def get_session(token, kind="admin"):
    """The session for this token, but only if it was created for the same kind of sign-in."""
    with _auth_lock:
        session = _sessions.get(token or "")
        if session and session["kind"] == kind and session["expires"] > time.time():
            return session
    return None


def login_blocked(address, limit=LOGIN_ATTEMPTS):
    with _auth_lock:
        recent = [t for t in _login_failures.get(address, []) if t > time.time() - LOGIN_WINDOW_SECONDS]
        _login_failures[address] = recent
        return len(recent) >= limit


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
.gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(13rem, 1fr)); gap: 1rem; }
.gallery figure { margin: 0; }
.gallery figure[hidden] { display: none; }
.gallery img { display: block; width: 100%; aspect-ratio: 4 / 3; object-fit: contain; background: #8a8a8a22;
               border-radius: 6px; }
.gallery figcaption { font-size: .85rem; margin-top: .3rem; text-align: center; overflow-wrap: anywhere; }
textarea { width: 100%; box-sizing: border-box; padding: .6rem .7rem; font: inherit; font-size: .9rem;
           border: 1px solid #8a8a8a; border-radius: 6px; background: Field; color: FieldText; }
.table-wrap.list { margin-top: 1.5rem; }
.table-wrap.list table { width: 100%; }
.table-wrap.list th, .table-wrap.list td { padding: .4rem .6rem; white-space: normal; }
.count { display: block; margin-top: .3rem; font-size: .8rem; opacity: .75; }
.button.small { padding: .3rem .9rem; margin-top: .3rem; font-size: .85rem; }
.thanks { text-align: center; }
.tree { width: 11rem; max-width: 60%; height: auto; margin-bottom: 1rem; }
"""


def page(title, body, wide=False, script=False):
    if script is True:
        script = "admin.js"
    script_tag = f'<script src="/static/{script}" defer></script>' if script else ""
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
        '<label for="password">Password</label>'
        '<input type="password" id="password" name="password" autocomplete="current-password" required autofocus>'
        '<button type="submit">Sign in</button></form>'
    )
    return page("Photographer sign-in", "\n".join(parts))


def render_mailing_list(entries):
    title = mailing_list_title()
    parts = [f"<h1>{esc(title)}</h1>",
             f"<p>{len(entries)} people, one entry per email address, taken from the submissions table.</p>",
             '<div class="toolbar">'
             '<a class="button" href="/admin/mailing-list.csv">Download as a file</a>'
             '<a class="button plain" href="/admin">Back to submissions</a></div>']
    if not entries:
        parts.append("<p>Nobody has submitted an email address yet.</p>")
        return page(title, "\n".join(parts))
    addresses = ", ".join(formataddr(entry) for entry in entries)
    parts.append('<label for="addresses">Ready to paste into an email</label>'
                 '<p class="hint">Paste into the <strong>Bcc</strong> box, not To or Cc, so that people '
                 "cannot see each other's addresses.</p>"
                 f'<textarea id="addresses" rows="6" readonly>{esc(addresses)}</textarea>')
    body = "".join(f"<tr><td>{esc(name)}</td><td>{esc(address)}</td></tr>" for name, address in entries)
    parts.append(f'<div class="table-wrap list"><table><thead><tr><th>Name</th><th>Email</th></tr></thead>'
                 f"<tbody>{body}</tbody></table></div>")
    return page(title, "\n".join(parts))


def render_guest_login(error=None):
    parts = [f'<div class="thanks">{TREE_SVG}<h1>Merry Christmas!</h1>',
             "<p>Enter the password you were given to see and download your pictures.</p></div>"]
    if error:
        parts.append(f'<div class="errors" role="alert">{esc(error)}</div>')
    parts.append(
        f'<form class="stack" method="post" action="{GUEST_PATH}/login">'
        '<label for="password">Password</label>'
        '<input type="password" id="password" name="password" autocomplete="off" required autofocus>'
        '<button type="submit">See the pictures</button></form>'
    )
    return page("Merry Christmas!", "\n".join(parts))


def render_guest_closed():
    return page("Merry Christmas!", f'<div class="thanks">{TREE_SVG}<h1>Merry Christmas!</h1>'
                                    "<p>The pictures are not ready yet. Please check back soon.</p></div>")


def render_guest_gallery(names):
    counts = download_counts()
    parts = ["<h1>Merry Christmas!</h1>",
             "<p>Scroll to find your pictures, then press <strong>Download</strong> under each one to save "
             "the full-size picture. Tap a picture to see it larger first.</p>",
             '<div class="gallery">']
    for name in names:
        full = f"{GUEST_PATH}/photo/" + quote(name, safe="")
        save = f"{GUEST_PATH}/download/" + quote(name, safe="")
        n = int(counts.get(name, 0))
        thumb = f"{GUEST_PATH}/thumb/" + quote(name, safe="")
        parts.append(
            f'<figure><a href="{full}" target="_blank" rel="noopener">'
            f'<img src="{thumb}" alt="Picture from the event" loading="lazy"></a>'
            f'<figcaption><a class="button small" href="{save}" download="{esc(name)}">Download</a>'
            f'<span class="count" data-n="{n}">{count_label(n)}</span></figcaption></figure>'
        )
    parts.append("</div>")
    return page("Merry Christmas!", "\n".join(parts), wide=True, script="guest.js")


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
        '<a class="button plain" href="/admin/photos">View photos</a>'
        '<a class="button plain" href="/admin/mailing-list">Mailing list</a>'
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


def render_photos(names):
    parts = ["<h1>Photos</h1>"]
    back = '<a class="button plain" href="/admin">Back to submissions</a>'
    if names is None:
        where = f"<code>{esc(PHOTOS_DIR)}</code>" if PHOTOS_DIR else "not set"
        parts.append(f'<div class="toolbar">{back}</div>')
        parts.append(f'<div class="errors" role="alert">The photo folder could not be opened. '
                     f"It is currently: {where}. Check the PHOTOS_DIR setting and that the drive is connected.</div>")
        return page("Photos", "\n".join(parts), wide=True)
    parts[0] = f"<h1>Photos ({len(names)})</h1>"
    parts.append(
        '<div class="toolbar">'
        '<input type="search" id="filter" placeholder="Search by file name" aria-label="Search photos">'
        f"{back}</div>"
    )
    if not names:
        parts.append("<p>There are no pictures in the folder yet.</p>")
    parts.append('<div class="gallery">')
    counts = download_counts()
    for name in names:
        url = "/admin/photos/file/" + quote(name, safe="")
        parts.append(
            f'<figure><a href="{url}" target="_blank" rel="noopener">'
            f'<img src="{url}" alt="{esc(name)}" loading="lazy"></a>'
            f'<figcaption>{esc(name)}<br><span class="count">{count_label(int(counts.get(name, 0)))}</span>'
            "</figcaption></figure>"
        )
    parts.append("</div>")
    return page("Photos", "\n".join(parts), wide=True, script="photos.js")


# Shows the new total straight away when Download is pressed; the server keeps the real count.
GUEST_JS = """
document.querySelector('.gallery').addEventListener('click', (e) => {
  const link = e.target.closest('a[download]');
  if (!link) return;
  const label = link.parentElement.querySelector('.count');
  const n = Number(label.dataset.n) + 1;
  label.dataset.n = n;
  label.textContent = n === 1 ? 'Downloaded once' : 'Downloaded ' + n + ' times';
});
"""


PHOTOS_JS = """
const filter = document.getElementById('filter');
filter.addEventListener('input', () => {
  const q = filter.value.trim().toLowerCase();
  for (const fig of document.querySelectorAll('.gallery figure')) {
    fig.hidden = q !== '' && !fig.querySelector('figcaption').textContent.toLowerCase().includes(q);
  }
});
"""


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
        """The visitor's address. Behind a proxy, that is the address the outermost proxy recorded."""
        forwarded = self.headers.get("X-Forwarded-For") if BEHIND_PROXY and hasattr(self, "headers") else None
        entries = [entry.strip() for entry in (forwarded or "").split(",") if entry.strip()]
        if len(entries) >= PROXY_HOPS:
            return entries[-PROXY_HOPS]
        return self.client_address[0]

    def _send(self, status, data, content_type="text/html; charset=utf-8", headers=(), length=None):
        """Send a response. data is bytes, or an open file (with its length) to stream."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data) if length is None else length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; img-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        if VISITORS_USE_HTTPS:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        if self.path.startswith(("/admin", GUEST_PATH)) and not any(n == "Cache-Control" for n, _ in headers):
            self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command == "HEAD":
            return
        if length is None:
            self.wfile.write(data)
        else:
            shutil.copyfileobj(data, self.wfile, 256 * 1024)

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

    def _session_cookie(self, token, max_age, kind="admin"):
        # Guests arrive from a link in an email or message, which a Strict cookie would not survive.
        name, path, same_site = ("session", "/admin", "Strict") if kind == "admin" else ("guest", GUEST_PATH, "Lax")
        return ("Set-Cookie", f"{name}={token}; Path={path}; HttpOnly; SameSite={same_site}; Max-Age={max_age}"
                              f"{'; Secure' if VISITORS_USE_HTTPS else ''}")

    def _session(self, kind="admin"):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            return None
        name = "session" if kind == "admin" else "guest"
        return get_session(cookie[name].value if name in cookie else None, kind)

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
        elif path == "/static/guest.js":
            self._send(200, GUEST_JS.encode("utf-8"), "text/javascript; charset=utf-8")
        elif path == "/static/photos.js":
            self._send(200, PHOTOS_JS.encode("utf-8"), "text/javascript; charset=utf-8")
        elif path == "/admin/photos":
            if self._session():
                self._html(200, render_photos(list_photos(PHOTOS_DIR)))
            else:
                self._redirect("/admin")
        elif path.startswith("/admin/photos/file/"):
            if self._session():
                self._send_photo(PHOTOS_DIR, unquote(path[len("/admin/photos/file/"):]))
            else:
                self._redirect("/admin")
        elif path == GUEST_PATH or path.startswith(GUEST_PATH + "/"):
            self._get_guest(path[len(GUEST_PATH):])
        elif path == "/admin/mailing-list":
            if self._session():
                self._html(200, render_mailing_list(mailing_list(load_rows())))
            else:
                self._redirect("/admin")
        elif path == "/admin/mailing-list.csv":
            if self._session():
                self._send(200, mailing_list_csv(mailing_list(load_rows())), "text/csv; charset=utf-8",
                           headers=[("Content-Disposition", f'attachment; filename="{mailing_list_title()}.csv"')])
            else:
                self._redirect("/admin")
        elif path == "/admin/export.csv":
            if self._session():
                self._send(200, csv_bytes(), "text/csv; charset=utf-8",
                           headers=[("Content-Disposition", 'attachment; filename="submissions.csv"')])
            else:
                self._redirect("/admin")
        else:
            self.send_error(404)

    do_HEAD = do_GET

    def _get_guest(self, rest):
        """The guests' download page and its pictures. rest is the path after GUEST_PATH."""
        if rest == "/":
            self._redirect(GUEST_PATH)
            return
        names = list_photos(FULL_PHOTOS_DIR)
        if rest == "":
            if not GUEST_PASSWORD_FILE.exists() or names is None:
                self._html(503, render_guest_closed())
            elif self._session("guest"):
                self._html(200, render_guest_gallery(names))
            else:
                self._html(200, render_guest_login())
        elif not self._session("guest"):
            self._redirect(GUEST_PATH)
        elif rest.startswith("/photo/"):
            self._send_photo(FULL_PHOTOS_DIR, unquote(rest[len("/photo/"):]))
        elif rest.startswith("/download/"):
            # The Download button. Counted each time, so it is never answered from the browser's cache.
            self._send_photo(FULL_PHOTOS_DIR, unquote(rest[len("/download/"):]), download=True)
        elif rest.startswith("/thumb/"):
            # The small copy keeps the page quick; fall back to the full-size picture if there is none.
            name = unquote(rest[len("/thumb/"):])
            small = name in (names or []) and name in (list_photos(PHOTOS_DIR) or [])
            self._send_photo(PHOTOS_DIR if small else FULL_PHOTOS_DIR, name)
        else:
            self.send_error(404)

    def _send_photo(self, directory, name, download=False):
        # Only names that list_photos() itself returned are served, so a request can never
        # reach a file outside the photo folder.
        if name not in (list_photos(directory) or []):
            self.send_error(404)
            return
        try:
            fh = open(Path(directory, name), "rb")
        except OSError:
            self.send_error(404)
            return
        headers = [("Cache-Control", "private, max-age=3600")]
        if download:
            headers = [("Cache-Control", "no-store"),
                       ("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name, safe='')}")]
            if self.command == "GET":
                count_download(name)
        with fh:
            self._send(200, fh, PHOTO_TYPES[os.path.splitext(name)[1].lower()],
                       headers=headers, length=os.fstat(fh.fileno()).st_size)

    def do_POST(self):
        path = self.path.partition("?")[0]
        if path == "/submit":
            self._post_submit()
        elif path == "/admin/login":
            self._post_login()
        elif path == GUEST_PATH + "/login":
            self._post_guest_login()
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
        password = form.get("password", [""])[0]
        if check_password(password):
            self._redirect("/admin", headers=[self._session_cookie(create_session(), SESSION_SECONDS)])
        else:
            record_login_failure(address)
            self._html(401, render_login("Wrong password."))

    def _post_guest_login(self):
        address = "guest:" + self.address_string()
        if login_blocked(address, GUEST_LOGIN_ATTEMPTS):
            self._html(429, render_guest_login("Too many wrong passwords. Wait a few minutes and try again."))
            return
        form = self._read_form(MAX_FORM_BYTES)
        if form is None:
            return
        if check_password(form.get("password", [""])[0], GUEST_PASSWORD_FILE):
            self._redirect(GUEST_PATH, headers=[self._session_cookie(create_session("guest"), SESSION_SECONDS, "guest")])
        else:
            record_login_failure(address)
            self._html(401, render_guest_login("That password is not right. Check it and try again."))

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
    if sys.argv[1:] in (["set-password"], ["set-guest-password"]):
        try:
            set_password_command(guest=sys.argv[1] == "set-guest-password")
        except (KeyboardInterrupt, EOFError):
            sys.exit("\nCancelled. The password was not changed.")
        return
    if sys.argv[1:]:
        sys.exit("Usage: python server.py                (start the server)\n"
                 "       python server.py set-password   (set or change the admin password)\n"
                 f"       python server.py set-guest-password   (set or change the {GUEST_PATH} password)")

    if BEHIND_PROXY and HOST not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("With BEHIND_PROXY=1 the server must listen on 127.0.0.1, so visitors can only reach it "
                 "through the proxy. Remove the HOST setting.")
    if not VISITORS_USE_HTTPS and not INSECURE_HTTP:
        sys.exit(
            "HTTPS is required: either set BEHIND_PROXY=1 and run Caddy in front of this server, or set\n"
            "TLS_CERT and TLS_KEY to your certificate and private key files. See README.md.\n"
            "(For local testing only, INSECURE_HTTP=1 runs without HTTPS.)"
        )
    if not PASSWORD_FILE.exists():
        sys.exit("No admin password has been set yet. Run this first:\n    python server.py set-password")

    if not GUEST_PASSWORD_FILE.exists():
        print(f"Note: {GUEST_PATH} is closed until you run: python server.py set-guest-password")
    elif list_photos(FULL_PHOTOS_DIR) is None:
        print(f"Note: {GUEST_PATH} is closed because the FULL_PHOTOS_DIR folder cannot be opened: "
              f"{FULL_PHOTOS_DIR or '(not set)'}")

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
