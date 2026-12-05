#!/usr/bin/env python3
"""A small web server that serves a form and appends each submission to a CSV file.

Standard library only. Run with:  python3 server.py
"""

import csv
import html
import os
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
CSV_PATH = Path(os.environ.get("CSV_PATH", Path(__file__).parent / "data" / "submissions.csv"))

MAX_BODY_BYTES = 64 * 1024

# The form is generated from this list, and it defines the CSV columns.
# To collect different information, edit it. Types: text, email, tel, number, date, textarea.
FIELDS = [
    {"name": "name", "label": "Name", "type": "text", "required": True, "max": 200},
    {"name": "email", "label": "Email", "type": "email", "required": True, "max": 200},
    {"name": "message", "label": "Message", "type": "textarea", "required": False, "max": 5000},
]

CSV_COLUMNS = ["submitted_at"] + [f["name"] for f in FIELDS]

_csv_lock = threading.Lock()

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: system-ui, sans-serif; line-height: 1.5; margin: 0;
         background: Canvas; color: CanvasText; }}
  main {{ max-width: 32rem; margin: 0 auto; padding: 3rem 1.25rem; }}
  h1 {{ font-size: 1.6rem; margin: 0 0 1.5rem; }}
  label {{ display: block; font-weight: 600; margin: 1rem 0 .3rem; }}
  input, textarea {{ width: 100%; box-sizing: border-box; padding: .6rem .7rem; font: inherit;
                    border: 1px solid #8a8a8a; border-radius: 6px; }}
  textarea {{ min-height: 8rem; resize: vertical; }}
  button {{ margin-top: 1.5rem; padding: .65rem 1.4rem; font: inherit; font-weight: 600;
           color: #fff; background: #7a3b1e; border: 0; border-radius: 6px; cursor: pointer; }}
  button:hover {{ background: #5f2d16; }}
  .errors {{ border-left: 4px solid #c0392b; padding: .5rem 1rem; margin-bottom: 1rem; }}
  .errors ul {{ margin: .25rem 0; padding-left: 1.2rem; }}
  .req {{ color: #c0392b; }}
</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""


def render_form(values=None, errors=None):
    values = values or {}
    parts = ["<h1>Submit your information</h1>"]
    if errors:
        items = "".join(f"<li>{html.escape(e)}</li>" for e in errors)
        parts.append(f'<div class="errors" role="alert">Please fix the following:<ul>{items}</ul></div>')
    parts.append('<form method="post" action="/submit">')
    for f in FIELDS:
        name = f["name"]
        value = html.escape(values.get(name, ""), quote=True)
        required = " required" if f.get("required") else ""
        star = ' <span class="req" aria-hidden="true">*</span>' if f.get("required") else ""
        attrs = f'id="{name}" name="{name}" maxlength="{f["max"]}"{required}'
        parts.append(f'<label for="{name}">{html.escape(f["label"])}{star}</label>')
        if f["type"] == "textarea":
            parts.append(f"<textarea {attrs}>{value}</textarea>")
        else:
            parts.append(f'<input type="{f["type"]}" {attrs} value="{value}">')
    parts.append('<button type="submit">Submit</button>')
    parts.append("</form>")
    return PAGE.format(title="Information form", body="\n".join(parts))


def render_thanks():
    body = '<h1>Thank you</h1>\n<p>Your information was saved.</p>\n<p><a href="/">Submit another response</a></p>'
    return PAGE.format(title="Thank you", body=body)


def validate(form):
    """Return (cleaned values, list of error messages)."""
    values, errors = {}, []
    for f in FIELDS:
        value = form.get(f["name"], [""])[0].strip().replace("\r\n", "\n")
        values[f["name"]] = value
        if f.get("required") and not value:
            errors.append(f'{f["label"]} is required.')
        elif len(value) > f["max"]:
            errors.append(f'{f["label"]} must be at most {f["max"]} characters.')
        elif f["type"] == "email" and value and ("@" not in value or " " in value):
            errors.append(f'{f["label"]} must be a valid email address.')
    return values, errors


def csv_safe(value):
    """Stop spreadsheet apps from treating user input as a formula."""
    if value and value[0] in "=+-@\t\r":
        return "'" + value
    return value


def append_row(values):
    row = {"submitted_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    row.update({k: csv_safe(v) for k, v in values.items()})
    with _csv_lock:
        CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
        write_header = not CSV_PATH.exists() or CSV_PATH.stat().st_size == 0
        with CSV_PATH.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
            if write_header:
                writer.writeheader()
            writer.writerow(row)


class Handler(BaseHTTPRequestHandler):
    def _send_html(self, status, page):
        data = page.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self._send_html(200, render_form())
        elif path == "/thanks":
            self._send_html(200, render_thanks())
        else:
            self.send_error(404)

    do_HEAD = do_GET

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/submit":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.send_error(411)
            return
        if length < 0 or length > MAX_BODY_BYTES:
            self.send_error(413)
            return
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        values, errors = validate(parse_qs(body, keep_blank_values=True))
        if errors:
            self._send_html(400, render_form(values, errors))
            return
        append_row(values)
        # Redirect so that reloading the page does not submit the form again.
        self.send_response(303)
        self.send_header("Location", "/thanks")
        self.send_header("Content-Length", "0")
        self.end_headers()


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Serving on http://{HOST}:{PORT}  (saving to {CSV_PATH})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
