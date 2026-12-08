# Running the photo booth in a Linux VM

This sets the photo booth up in an Ubuntu Server VM, behind the Caddy that already runs on the
host PC. The program is the same `server.py` that Windows uses; only the way it is installed and
started differs.

```
visitor --HTTPS--> Caddy on the host PC --HTTP--> Caddy in the VM --> photo booth
```

The host's Caddy holds the certificate. The VM only ever talks to the host.

## 1. Create the VM

In VMware, create a VM from the **Ubuntu Server 26.04 LTS** installer with 2 GB of memory, a 20 GB
disk, and its network adapter set to **NAT**.

During Ubuntu's installer:

- On the **network** screen, edit the adapter's IPv4 settings and choose **Manual**. Using the first
  three numbers of your VMware NAT network (Edit > Virtual Network Editor, the NAT row):

  | Field | Value (example network 192.168.146) |
  |---|---|
  | Subnet | `192.168.146.0/24` |
  | Address | `192.168.146.10` |
  | Gateway | `192.168.146.2` |
  | Name servers | `192.168.146.2` |

- Tick **Install OpenSSH server**. It is how you copy files in from the host.

## 2. Copy the project into the VM

In PowerShell on the host PC, from the folder that contains the project folder (replace `you` with
the user name you chose in the installer, and the address with your VM's):

```powershell
scp -r .\copper-beech-webserver you@192.168.146.10:
```

## 3. Install

In the VM (at its console, or with `ssh you@192.168.146.10` from the host):

```bash
cd copper-beech-webserver
```

```bash
sudo bash linux/install.sh
```

It asks for the host PC's address on the VMware network (normally ending in `.1`; the suggested
answer is usually right), the web address, and the two passwords. Then it:

- installs Python and Caddy, and the program under `/opt/photobooth`;
- runs the program as a service under its own locked-down user, starting with the VM;
- sets the firewall so the VM accepts connections only from the host PC, and cannot itself
  connect to the host PC or the rest of the office network;
- prints the two things left to do on the host, with your real addresses filled in.

## 4. Copy the pictures in

From PowerShell on the host:

```powershell
scp "F:\Photos - Edited\2026 Santa - Edited\2026 - Santa - Small\*" you@192.168.146.10:/srv/photobooth/small/
```

```powershell
scp "F:\path\to\the full-size pictures\*" you@192.168.146.10:/srv/photobooth/full/
```

Files with the same name in both folders are paired: the small one is the preview, the full one is
the download. New pictures show up when the page is refreshed.

## 5. Point the host's Caddy at the VM

Add this to the Caddyfile on the host PC (next to the telehealth entry), then restart Caddy there:

```
santa.copperbeechcounseling.org {
	reverse_proxy 192.168.146.10:80
}
```

## Everyday commands

Run `sudo photobooth` in the VM to see these:

| Command | What it does |
|---|---|
| `sudo photobooth status` | Shows whether the server and Caddy are running |
| `sudo photobooth set-password` | Changes the photographer's password |
| `sudo photobooth set-guest-password` | Changes the guests' password |
| `sudo photobooth logs` | Shows recent activity and errors |
| `sudo photobooth restart` | Restarts the server |
| `sudo photobooth delete-photos` | Deletes every picture copied to the VM (asks first) |

## Updating

Copy the new project folder into the VM as in step 2, then run `sudo bash linux/install.sh` again.
It replaces the program and restarts it, and leaves settings, passwords, submissions and pictures
alone. To go through the first-time questions again, add `--setup`.

## Where things are

| What | Where |
|---|---|
| Program | `/opt/photobooth/server.py` |
| Submissions and password hashes | `/var/lib/photobooth/` (readable only by the service) |
| Pictures | `/srv/photobooth/small/` and `/srv/photobooth/full/` |
| Settings | `/etc/photobooth.env` |
| The VM's Caddy configuration | `/etc/caddy/Caddyfile` |

To download the submissions, use the **Download CSV** button on the admin page.
