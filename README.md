# copper-beech-webserver

A photo booth sign-up server. Guests fill in a public form (name, email, phone number
and up to five picture numbers). Each submission is saved
as a row in a CSV file. The photographer signs in at `/admin` to see the rows as a table,
edit any cell, delete rows, search by picture number and download the CSV.

It uses only the Python standard library (Python 3.9+), so there is nothing to install.

**Setting it up on the shared server?** Start with [DEPLOY.md](DEPLOY.md): what the project
needs from the machine, how to install and run it, and what has and has not been tested.

## Run with HTTPS

The server refuses to run on a public address without HTTPS. There are two ways to provide it.
Both need a domain name whose DNS record points at this computer's public IP address, with
ports 80 and 443 reaching the computer (forwarded on the router, allowed in the firewall).

### Option 1: Caddy (simplest)

[Caddy](https://caddyserver.com/) sits in front of the server, and gets and renews the
certificate by itself.

1. Put your domain name in `Caddyfile`.
2. Choose the photographer's password (see [The admin password](#the-admin-password)):

   ```bash
   python3 server.py set-password
   ```

3. Start this server in proxy mode. It then listens only on `127.0.0.1:8000`:

   ```bash
   BEHIND_PROXY=1 python3 server.py
   ```

4. In the same folder, start Caddy:

   ```bash
   caddy run
   ```

**On Windows:** download `caddy.exe` into this folder, put your domain in `Caddyfile`, then
double-click `start.bat`. The first time, it asks you to choose the password; after that it
starts both programs. To change the password later, double-click `set-password.bat`.

**In a Linux VM:** see [linux/README.md](linux/README.md). An installer sets the server up as a
service behind the host PC's Caddy. Windows and Linux run the same `server.py`, so every feature
and fix applies to both.

### Option 2: your own certificate files

If you have the certificate and its private key as PEM files, the server can use them directly
(ports 443 and 80 need root on Linux):

```bash
sudo TLS_CERT=/path/to/fullchain.pem TLS_KEY=/path/to/privkey.pem \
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
| `PASSWORD_FILE`  | `data/admin_password.hash` | Where the hash of the admin password is stored. |
| `PROXY_HOPS`     | `1`                    | Number of proxies in front of the server: `1` for one Caddy on the same machine, `2` for Caddy on a host PC plus Caddy in a VM. The Linux installer sets it. |
| `PORT`           | `8443` (`8000` behind a proxy) | Port to listen on. |
| `HTTP_PORT`      | off                    | If set, a plain-HTTP port that only redirects to HTTPS. |
| `HOST`           | `0.0.0.0` (`127.0.0.1` behind a proxy) | Address to listen on. |
| `PHOTOS_DIR`     | off                    | Folder of pictures shown to the signed-in photographer at `/admin/photos`. Set in `start.bat` on Windows. |
| `FULL_PHOTOS_DIR` | off                   | Folder of full-size pictures guests download at `/merrychristmas`. Set in `start.bat` on Windows. |
| `GUEST_PASSWORD_FILE` | `data/guest_password.hash` | Where the hash of the guests' password is stored. |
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

## The admin password

The password is never written in a script, a setting or the repository. `server.py set-password`
asks for it on the console and stores only a salted scrypt hash in `data/admin_password.hash`.
On Linux and macOS that file is readable only by the user that runs the server. `data/` is ignored by git, so it
is not pushed to GitHub. The hash cannot be turned back into the password; if the password is
forgotten, run `set-password` again to choose a new one. A change takes effect immediately,
without restarting the server.

## The guests' download page

`/merrychristmas` lets people from the event download their full-size pictures. It has its own
password, separate from the photographer's:

```bash
python3 server.py set-guest-password
```

(On Windows, double-click `set-guest-password.bat`.) Like the admin password, only a salted hash
is stored, in `data/guest_password.hash`, which git ignores. The page stays closed until both that
password and `FULL_PHOTOS_DIR` are set. Previews come from `PHOTOS_DIR` when a picture of the same
file name exists there, so the page loads quickly; the Download button always gives the full-size
file. Everyone with the password can see every picture in the folder.

Each Download button has a counter beside it that goes up by one every time it is pressed. The
totals are kept in `download_counts.json` next to the submissions file, and also appear under each
picture on the photographer's photo page. Only the totals are stored, not who pressed.

For 2026 the page shows no picture numbers and has no search, because numbers were not matched to
people at the event; guests scroll to find their own pictures.

### Idea for next year (not built)

Recorded at the owner's request in December 2026, to pick up before the next event. Do not build it
until asked.

- Guests would sign in **by name** instead of sharing one password.
- Pictures would be kept in **numbered folders**, so each guest is shown only the pictures in the
  folders that belong to them.
- The sign-up form keeps its picture number boxes for this reason: the numbering system is to be
  fixed for next year, not dropped.

## The mailing list

The **Mailing list** button on the admin page builds "*year* - Santa Picture Mailing List" from the
submissions: one name per email address, sorted by name. It can be copied straight into an email's
Bcc box or downloaded as a CSV file.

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

## Email connection for Claude Desktop

The `email-mcp` folder is a separate tool: it lets Claude Desktop search, read and draft email
in a copperbeechcounseling.org mailbox. It is not part of the web server. See
[email-mcp/README.md](email-mcp/README.md).

## Change the fields

Edit the `FIELDS` list near the top of `server.py`. The form, the admin table and the CSV
columns are all generated from it.
