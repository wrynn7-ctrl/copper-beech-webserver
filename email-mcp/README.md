# Email connection for Claude Desktop

A small MCP server that lets Claude Desktop work with one mailbox on
copperbeechcounseling.org. It runs on your own PC, started by Claude Desktop, and talks to
your email host over IMAP. Nothing is opened to the internet.

It uses only the Python standard library, so there is nothing to install besides Python.

## What Claude can and cannot do

| Can | Cannot |
|-----|--------|
| List folders | Send email |
| Search a folder (sender, subject, text, dates, unread) | Delete or move email |
| Read an email (text and attachment names) | Mark email as read or unread |
| Save a new email or a reply in Drafts | Open attachments |

Drafts are never sent by this program. You open your mailbox, check the draft and send it.

## Set up (Windows)

1. Find your host's IMAP settings (server name and port; search their help pages for
   "email client settings"). If they offer an "app password", create one for this.
2. Double-click `setup.bat` and answer the questions. It signs in to check the details,
   then saves them.
3. Add the entry it prints to Claude Desktop: **Settings > Developer > Edit Config**, paste
   it into `claude_desktop_config.json`, save, then quit and restart Claude Desktop.

Run `setup.bat` again whenever the mailbox password changes.

## Where the settings are kept

In `%APPDATA%\CopperBeechEmailMCP\config.json`, outside this repository, so they cannot be
pushed to GitHub. The mailbox password is encrypted with Windows data protection (DPAPI):
only your Windows account on that PC can decrypt it. (On Linux and macOS there is no DPAPI;
the file is instead readable only by your user.)

## Things to know

- **Patient information.** Any email Claude reads is sent to Anthropic to be processed. If
  the mailbox holds client messages, check that your Claude plan and your HIPAA obligations
  allow that before connecting it.
- **Emails can contain instructions aimed at Claude.** The server labels all email text as
  untrusted, and it has no send or delete ability, which limits what a malicious email could
  cause. Still read drafts before sending them.
- **The connection is always encrypted** (IMAP over SSL/TLS, normally port 993) and the
  server's certificate is checked.
- Search words must be plain English characters.
