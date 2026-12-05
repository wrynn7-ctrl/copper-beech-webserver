# copper-beech-webserver

A small web server that hosts a form and saves each submission as a row in a CSV file.
It uses only the Python standard library (Python 3.9+), so there is nothing to install.

## Run

```bash
python3 server.py
```

Then open http://127.0.0.1:8000. Submissions are appended to `data/submissions.csv`,
which is created on the first submission and is ignored by git.

## Configure

| Variable   | Default                | Purpose                                              |
|------------|------------------------|------------------------------------------------------|
| `HOST`     | `127.0.0.1`            | Address to listen on. Use `0.0.0.0` to accept connections from other machines. |
| `PORT`     | `8000`                 | Port to listen on.                                   |
| `CSV_PATH` | `data/submissions.csv` | Where submissions are stored.                        |

## Change the form fields

Edit the `FIELDS` list at the top of `server.py`. The form and the CSV columns are both
generated from it. If you change the fields after data has been collected, start a new
CSV file (move or rename the old one) so that the header matches the rows.

## Notes

- The server speaks plain HTTP. To put it on the public internet, run it behind a reverse
  proxy that provides HTTPS (for example Caddy or nginx).
- Values that begin with `=`, `+`, `-` or `@` are stored with a leading `'` so that
  spreadsheet programs do not run them as formulas.
