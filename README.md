# copper-beech-webserver

A photo booth sign-up server. Guests fill in a public form (name, email, phone number,
street address, town, zip code and up to five picture numbers). Each submission is saved
as a row in a CSV file. The photographer signs in at `/admin` to see the rows as a table,
edit any cell, delete rows, search by picture number and download the CSV.

It uses only the Python standard library (Python 3.9+), so there is nothing to install.

## Run with HTTPS

The server only starts with a TLS certificate. You need a domain name that points at the
server, and a certificate for it. With [certbot](https://certbot.eff.org/) (free, from
Let's Encrypt), while nothing else is using port 80:

```bash
sudo certbot certonly --standalone -d booth.example.com
```

Then start the server (ports 443 and 80 need root):

```bash
sudo TLS_CERT=/etc/letsencrypt/live/booth.example.com/fullchain.pem \
     TLS_KEY=/etc/letsencrypt/live/booth.example.com/privkey.pem \
     ADMIN_PASSWORD='choose-a-long-password' \
     PORT=443 HTTP_PORT=80 \
     python3 server.py
```

- Guests use `https://booth.example.com/`
- The photographer uses `https://booth.example.com/admin`

Certificates from Let's Encrypt last 90 days. The server reads the certificate when it
starts, so restart it after each renewal.

## Windows

Edit `start.bat` in Notepad (right-click, Edit): set `ADMIN_PASSWORD` and the two
certificate paths at the top, save, then double-click it. Keep your edited copy to
yourself, because it contains the password.

## Settings

| Variable         | Default                | Purpose |
|------------------|------------------------|---------|
| `TLS_CERT`       | (required)             | Certificate file (full chain, PEM). |
| `TLS_KEY`        | (required)             | Private key file (PEM). |
| `ADMIN_PASSWORD` | random, printed at start | Password for `/admin`. Set it, or a new one is generated on every start. |
| `PORT`           | `8443`                 | HTTPS port. |
| `HTTP_PORT`      | off                    | If set, a plain-HTTP port that only redirects to HTTPS. |
| `HOST`           | `0.0.0.0`              | Address to listen on. |
| `CSV_PATH`       | `data/submissions.csv` | Where submissions are stored. |
| `INSECURE_HTTP`  | off                    | `1` runs without HTTPS. For testing on your own machine only. |

## Try it locally

With a self-signed certificate (the browser will show a warning):

```bash
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 30 -subj /CN=localhost
```

```bash
TLS_CERT=cert.pem TLS_KEY=key.pem ADMIN_PASSWORD=test python3 server.py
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
  when the server restarts. Five wrong passwords from one address lock sign-in from that
  address for five minutes.

## Change the fields

Edit the `FIELDS` list near the top of `server.py`. The form, the admin table and the CSV
columns are all generated from it.
