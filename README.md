# copper-beech-webserver

A photo booth sign-up server. Guests fill in a public form (name, email, phone number
and up to five picture numbers). Each submission is saved
as a row in a CSV file. The photographer signs in at `/admin` to see the rows as a table,
edit any cell, delete rows, search by picture number and download the CSV.

Signing in takes three things: the username `admin`, a password, and a 6-digit code from an
authenticator app on the photographer's phone (two-factor authentication).

It uses only the Python standard library (Python 3.9+), so there is nothing to install.

## Set up sign-in (once, on the server)

```bash
python3 server.py setup
```

It asks you to choose a password (12 characters or more), then shows a key to type into an
authenticator app (Google Authenticator, Microsoft Authenticator, Authy, 1Password and
others), and checks one code from the app before saving. On Windows, `start.bat` runs this
by itself the first time; `start.bat setup` runs it again later.

The result is saved in `data/admin.json`, on the server only (`data/` is ignored by git):

- The password is stored as a salted scrypt hash, never as typed. Nobody who reads the file
  can see the password.
- The authenticator key has to be stored readable, because the server needs it to work out
  the codes. Keep `data/admin.json` private: do not copy, email or upload it.

Forgot the password or lost the phone? Run setup again on the server. It replaces both.

## Run with HTTPS

The server refuses to run on a public address without HTTPS. There are two ways to provide it.
Both need a domain name whose DNS record points at this computer's public IP address, with
ports 80 and 443 reaching the computer (forwarded on the router, allowed in the firewall).

### Option 1: Caddy (simplest)

[Caddy](https://caddyserver.com/) sits in front of the server, and gets and renews the
certificate by itself.

1. Put your domain name in `Caddyfile`.
2. Start this server in proxy mode. It then listens only on `127.0.0.1:8000`:

   ```bash
   BEHIND_PROXY=1 python3 server.py
   ```

3. In the same folder, start Caddy:

   ```bash
   caddy run
   ```

**On Windows:** download `caddy.exe` into this folder, edit `Caddyfile` in Notepad, then
double-click `start.bat`. The first time, it runs the sign-in setup above, then starts both
programs.

### Option 2: your own certificate files

If you have the certificate and its private key as PEM files, the server can use them directly
(ports 443 and 80 need root on Linux):

```bash
sudo TLS_CERT=/path/to/fullchain.pem TLS_KEY=/path/to/privkey.pem \
\
     PORT=443 HTTP_PORT=80 \
     python3 server.py
```

The server reads the certificate when it starts, so restart it after each renewal.

Either way, guests use `https://your-domain/` and the photographer uses `https://your-domain/admin`.

## Settings

| Variable         | Default                | Purpose |
|------------------|------------------------|---------|
| `BEHIND_PROXY`   | off                    | `1` when Caddy (or another reverse proxy on this machine) provides HTTPS. |
| `TLS_CERT`       |                        | Certificate file (full chain, PEM), for option 2. |
| `TLS_KEY`        |                        | Private key file (PEM), for option 2. |
| `AUTH_PATH`      | `data/admin.json`      | Where the sign-in details from `server.py setup` are stored. |
| `PORT`           | `8443` (`8000` behind a proxy) | Port to listen on. |
| `HTTP_PORT`      | off                    | If set, a plain-HTTP port that only redirects to HTTPS. |
| `HOST`           | `0.0.0.0` (`127.0.0.1` behind a proxy) | Address to listen on. |
| `CSV_PATH`       | `data/submissions.csv` | Where submissions are stored. |
| `INSECURE_HTTP`  | off                    | `1` runs without HTTPS. For testing on your own machine only. |

## Try it locally

With a self-signed certificate (the browser will show a warning):

```bash
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 30 -subj /CN=localhost
```

```bash
TLS_CERT=cert.pem TLS_KEY=key.pem python3 server.py
```

Then open https://localhost:8443.

## The data

- The CSV has one row per submission: `id`, `submitted_at` (UTC), the contact fields, and
  `picture_1` to `picture_5`. It is rewritten atomically on every change and is readable
  only by the user that runs the server. `data/` is ignored by git.
- Values that begin with `=`, `+`, `-` or `@` (for example a phone number like `+1 555…`)
  are stored with a leading `'` so that spreadsheet programs do not run them as formulas.
  The admin table shows them without it.
- The table is only visible after signing in. Sessions last 12 hours and are forgotten
  when the server restarts.
- Five failed sign-ins from one address lock sign-in from that address for five minutes.
  The error message never says which of the three parts was wrong.
- Each 6-digit code works once, so a code someone glimpsed cannot be used again.

## Change the fields

Edit the `FIELDS` list near the top of `server.py`. The form, the admin table and the CSV
columns are all generated from it.
