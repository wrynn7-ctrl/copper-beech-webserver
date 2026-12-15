# Deploying the photo booth on the shared server

For whoever is setting up the shared home server and has not seen this project before.
Everything here is for the **Linux VM** setup, which is the decided way to run it. (A Windows
setup also exists, `start.bat`; it is not what the shared server uses.)

## 1. At a glance

| | |
|---|---|
| What it does | A small website for a yearly Santa photo event: a public sign-up form, a password-protected admin page for the photographer, and a password-protected page (`/merrychristmas`) where guests download their pictures. |
| Host or VM | **Its own virtual machine.** It is reachable from the internet, so it is kept apart from the telehealth server and everything else on the host. |
| Operating system | Ubuntu Server 26.04 LTS (no desktop). |
| Hypervisor | Developed against VMware Workstation with a NAT network. For the new server: **not decided yet.** |
| Web address | `santa.copperbeechcounseling.org` |
| Runs as | System user `photobooth` (no login, no home directory of its own). Caddy runs as Ubuntu's `caddy` user. |
| Memory / disk / graphics | 2 GB memory, 20 GB disk plus room for the pictures (their total size has not been measured). No graphics card. |
| Outbound internet | Ubuntu's package servers (updates) and `github.com` (fetching new versions). Nothing while running: it sends no email and calls no outside service. |

Ports, all inside the VM:

| Port | Protocol | Program | Who must be able to reach it |
|---|---|---|---|
| 8000/tcp | HTTP | `server.py` | This VM only (bound to `127.0.0.1`) |
| 80/tcp | HTTP | Caddy in the VM | The host machine only |
| 22/tcp | SSH | OpenSSH | The host machine only |

The VM listens on nothing else and holds no certificate. Visitors reach it only through the
**Caddy on the host**, which owns ports 80 and 443 and the certificates:

```
visitor --HTTPS 443--> Caddy on the host --HTTP 80--> Caddy in the VM --HTTP 8000--> server.py
```

## 2. Before installing

- A VM running Ubuntu Server 26.04 LTS, with a **fixed address** on a private network shared
  only with the host. (On VMware NAT the convention used so far: host `.1`, gateway and DNS
  `.2`, VM `.10`. The actual network numbers are not recorded in this repository.)
- Caddy already running on the host on ports 80 and 443 (it also serves telehealth).
- A DNS record for `santa.copperbeechcounseling.org` pointing at the server's public address.
  Whether that record exists, and whether the public address is fixed: **not confirmed.**
- The owner present at a terminal: the installer asks them to type two passwords.

## 3. Installing

In the VM. Clone inside the VM; a copy made through Windows gets line endings that break the
scripts. All work is on the branch named below (`main` holds only the licence).

```bash
sudo apt update && sudo apt install -y git
```

```bash
git clone --branch claude/focused-curie-5zms6u https://github.com/wrynn7-ctrl/copper-beech-webserver.git
```

```bash
cd copper-beech-webserver && sudo bash linux/install.sh
```

The installer asks three things:

1. **Address of the host on the private network**, as the VM sees it (VMware NAT: ends `.1`).
2. **Web address**: press Enter for `santa.copperbeechcounseling.org`.
3. **Two passwords**, typed by the owner: the photographer's (10+ characters) and the guests'
   (8+ characters). They must differ.

It then installs `python3`, `caddy`, `ufw` and `openssh-server`, creates the `photobooth` user,
writes the files listed in section 5, sets the firewall (section 4), and starts everything. It
finishes by printing the two host-side steps with the real addresses filled in:

- Copy the pictures in from wherever they are kept, small copies and full-size copies with
  matching file names:

  ```bash
  scp /path/to/small/* USER@VM-ADDRESS:/srv/photobooth/small/
  ```

  ```bash
  scp /path/to/full/* USER@VM-ADDRESS:/srv/photobooth/full/
  ```

- Add the site to the host's Caddyfile and reload the host's Caddy (section 4).

## 4. Network and firewall

**Router:** forward TCP 80 and 443 to the **host**, never to the VM. These are the same two
ports telehealth uses; one Caddy on the host serves every site by name.

**Host Caddyfile:** add this entry. Caddy obtains and renews the certificate by itself.

```
santa.copperbeechcounseling.org {
	reverse_proxy VM-ADDRESS:80
}
```

The host's Caddy must be the first thing visitors connect to. The VM is set for exactly two
proxies (`PROXY_HOPS=2`); if another proxy is ever put in front, that number must change or
sign-in lockouts will apply to the wrong addresses.

**VM firewall (`ufw`), set by the installer:**

| Direction | Rule |
|---|---|
| In | Deny everything, except TCP 80 and TCP 22 **from the host's address only** |
| Out | Allow to the gateway; deny to `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`; allow the rest (the internet) |

So the VM can fetch updates but cannot open connections to the host or the home network. If
the VM's DNS server is not its gateway, name lookups will fail until this is added:

```bash
sudo ufw insert 1 allow out to DNS-SERVER-ADDRESS port 53
```

**Keep it away from:** the telehealth server, the dictation server, and every other device on
the home network. See section 9.

## 5. What it stores

| What | Where | Back up? | If lost |
|---|---|---|---|
| Sign-up submissions (names, emails, phone numbers, picture numbers) | `/var/lib/photobooth/submissions.csv` | **Yes.** Personal data. | Gone for good. The mailing list is built from it. |
| Download counts (file name and a number; nothing about who) | `/var/lib/photobooth/download_counts.json` | Optional | The counters start again from zero. |
| Photographer's password, as a salted hash | `/var/lib/photobooth/admin_password.hash` | Optional | Server will not start until `sudo photobooth set-password` is run. |
| Guests' password, as a salted hash | `/var/lib/photobooth/guest_password.hash` | Optional | `/merrychristmas` shows "not ready" until `sudo photobooth set-guest-password` is run. |
| Pictures (copies) | `/srv/photobooth/small/`, `/srv/photobooth/full/` | No | Copy them in again; the originals stay with the owner. |
| Settings | `/etc/photobooth.env`, `/etc/caddy/Caddyfile` | No | Re-create with `sudo bash linux/install.sh --setup`. |

`/var/lib/photobooth/` is readable only by the `photobooth` user. Where backups go and how
often: **not decided yet.**

The pictures are kept in the VM only for a while; the owner deletes them with
`sudo photobooth delete-photos`. How long they stay: **not decided yet.**

**Not stored:** the passwords themselves (only hashes); sign-in sessions (memory only, so a
restart signs everyone out); any payment details; the content of form submissions in logs. The
log does record one line per request: visitor address, time and page.

## 6. Running it

Two services, both started at boot by systemd (the installer enables them): `photobooth` and
`caddy`. `photobooth` restarts itself if it crashes.

| To | Run |
|---|---|
| See whether both are running | `sudo photobooth status` |
| Start / stop / restart the server | `sudo systemctl start photobooth` / `stop` / `restart` |
| See recent messages | `sudo photobooth logs` |
| Follow messages live | `sudo journalctl -f -u photobooth` |
| Change a password | `sudo photobooth set-password` or `sudo photobooth set-guest-password` (no restart needed) |
| Delete all pictures | `sudo photobooth delete-photos` |

## 7. Updating

In the VM, in the cloned folder:

```bash
git pull && sudo bash linux/install.sh
```

A repeat run replaces the program and restarts it. Settings, passwords, submissions and
pictures are untouched.

## 8. Secrets and configuration

Secrets (values are never written in this repository or on any command line):

| Secret | Kept where | Who knows the value |
|---|---|---|
| Photographer's password | Hash only, `/var/lib/photobooth/admin_password.hash` | The owner |
| Guests' password | Hash only, `/var/lib/photobooth/guest_password.hash` | The owner, who gives it to the event's guests |

There are no API keys, and no certificate or private key in the VM. The certificate lives with
the host's Caddy.

Settings, in `/etc/photobooth.env` (not secret; restart after changing):

| Name | Value | Meaning |
|---|---|---|
| `BEHIND_PROXY` | `1` | Listen on `127.0.0.1` only and expect a proxy in front |
| `PORT` | `8000` | The server's port |
| `PROXY_HOPS` | `2` | Number of proxies in front (host Caddy, VM Caddy) |
| `CSV_PATH` | `/var/lib/photobooth/submissions.csv` | Submissions file |
| `PASSWORD_FILE` | `/var/lib/photobooth/admin_password.hash` | Photographer's password hash |
| `GUEST_PASSWORD_FILE` | `/var/lib/photobooth/guest_password.hash` | Guests' password hash |
| `PHOTOS_DIR` | `/srv/photobooth/small` | Preview pictures |
| `FULL_PHOTOS_DIR` | `/srv/photobooth/full` | Full-size pictures |

The host's address is also written into `/etc/caddy/Caddyfile` (as `trusted_proxies`) and into
the firewall rules. If the host's address changes, run `sudo bash linux/install.sh --setup`.

## 9. Sharing the machine

**Needs from the host:**

- The host's Caddy on ports 80 and 443, with the entry in section 4. This is the only thing it
  shares with the telehealth server (`telehealth.copperbeechcounseling.org`).
- A private network to the VM, and a way to copy pictures in over SSH.

**Must be isolated from:**

- **The dictation server (host, TCP 8765, home network only).** This VM is internet-facing, so
  it must not be able to reach port 8765. The VM's own firewall already refuses outbound
  connections to private addresses, but that rule lives inside the VM. The host should also
  refuse connections that the VM starts, on every port; the VM never needs to start one. How
  to do that depends on the host's operating system and hypervisor: **not decided yet.**
- **The telehealth server.** Same rule: the VM must not be able to connect to it directly.
- **The home network.** On a NAT network, traffic from the VM to other home devices appears to
  come from the host, so a home-network-only rule on another device does not keep the VM out.
  Block it at the host.

It does not use the graphics card and will not compete with the dictation server for it.

The main website (`www.copperbeechcounseling.org` and `.com`) was planned to be served from
this same VM by its Caddy. It is being built in a separate project and is not in this
repository; whether it shares this VM: **not decided yet.**

`email-mcp/` in this repository is unrelated to the server. It runs on the owner's own PC next
to Claude Desktop and should not be installed on the shared server.

## 10. Checked and not checked

**Run on a real machine** (the owner's Ubuntu 26.04.1 VM under VMware on Windows 11):

- Cloning the repository and starting `linux/install.sh`.
- Package installation: Ubuntu installed Caddy **2.6.2**, which rejected the Caddyfile the
  installer wrote at the time. The installer was changed to a form Caddy 2.6 accepts.
- **Whether the corrected installer then ran to the end was not reported back.** Treat the
  firewall, password and start-up steps as unconfirmed on a real machine.

**Run only in a development container** (Ubuntu 24.04, no systemd, no firewall):

- The installer's file layout, the first-run and update paths, and `--setup`, with the package
  manager, `systemctl` and `ufw` replaced by stand-ins.
- `server.py` running as the `photobooth` user behind two chained Caddy 2.10 instances: correct
  visitor addresses, faked addresses ignored, per-visitor sign-in lockout, guest sign-in,
  previews, full-size downloads, and `delete-photos`.
- Every page of the site in a real browser.

**Not checked anywhere:**

- The `ufw` rules, including the outbound blocks and whether updates still work with them.
- The service starting and restarting under systemd (its file was only syntax-checked).
- The current Caddyfile on Caddy 2.6.2 specifically.
- The host's Caddy forwarding to the VM, and a visitor reaching the site from the internet.
- Any hypervisor other than VMware Workstation, and the new server's hardware.
- Backups and restoring from one.
