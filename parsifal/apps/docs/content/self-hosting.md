# Self-hosting

A Parsifal instance is one process and one directory. The database is SQLite;
the studies' PDFs, backups and (by default) collected static files live in the
**data directory** (`PARSIFAL_DATA_DIR`, `./data` or `/data` in Docker).

## Docker

```bash
git clone https://github.com/hjunior29/parsifal-ai.git && cd parsifal-ai
cp .env.example .env     # set SECRET_KEY: python -c "import secrets; print(secrets.token_urlsafe(50))"
docker compose build
docker compose run --rm parsifal init --username alice --email you@example.org --token "my laptop"
docker compose up -d     # http://localhost:8000
```

`init` applies migrations, loads the default digital libraries, creates the
administrator (a random password is printed unless `--password` is given) and,
with `--token`, prints an API token once. The container's default command
(`serve`) migrates on every start and runs gunicorn; `docker compose run --rm
parsifal manage <command>` runs any management command.

## Native (systemd)

Python 3.12 and a virtualenv, run by systemd with the same start-up as the
container: `deploy/systemd/parsifal.service`, step by step in the repository's
`doc/16-self-hosting.md` (Option B).

## Fly.io

No server of your own: one small machine that stops while nobody uses it, with
the data on a volume. From the repository, with `flyctl` logged in:

```bash
make fly-setup FLY_APP=meu-parsifal
make fly-init FLY_APP=meu-parsifal USERNAME=alice
```

## Settings that matter

| Variable | Default | Purpose |
|----------|---------|---------|
| `SECRET_KEY` | insecure placeholder | Required for any reachable instance. |
| `DEBUG` | `True` (`False` in Docker) | Never `True` when reachable by others. |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost` (`*` in Docker) | Host names of the instance. |
| `PARSIFAL_DATA_DIR` | `./data` (`/data`) | Database, the studies' PDFs (`files/`), backups. |
| `PARSIFAL_ALLOW_SIGNUP` | `False` | Open registration. |
| `PARSIFAL_HTTPS` | `False` | Secure cookies, HSTS and HTTPS redirect when behind TLS. |
| `CSRF_TRUSTED_ORIGINS` | empty | Public origin when it differs from the host Django sees. |
| `PARSIFAL_PDF_MAX_MB` | `50` | Largest PDF accepted per study, and largest file per manuscript version. |
| `PARSIFAL_REVIEW_BACKUPS_KEEP` | `10` | Backups kept per review (Review settings → Backups). |
| `PARSIFAL_BACKUP_KEEP` | `10` | Docker: instance backups kept when `serve` takes one before migrations. |
| `PARSIFAL_FILES_BUCKET` | empty | Keep the PDFs in an S3-compatible bucket (next section). |

## Full texts in a bucket

Each study may have one PDF, kept in `<data dir>/files/` and read only through
a route that checks the reader is a member of the review. To keep the PDFs in
a bucket instead (Tigris, Cloudflare R2, MinIO, AWS S3), set:

```
PARSIFAL_FILES_BUCKET=my-papers
AWS_ENDPOINT_URL_S3=https://fly.storage.tigris.dev   # your provider's endpoint
AWS_REGION=auto
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
```

The bucket stays private: the browser gets a signed link that expires (5
minutes, `PARSIFAL_FILES_LINK_SECONDS`). The Docker image already has the S3
client; a plain-Python install needs `pip install -r requirements/s3.txt`.
Existing PDFs are not moved when you switch: copy them over first.

## HTTPS

Put a reverse proxy (Caddy, nginx, Traefik) in front of port 8000, forward
`X-Forwarded-Proto`, and set `PARSIFAL_HTTPS=True`, `ALLOWED_HOSTS` and
`CSRF_TRUSTED_ORIGINS=https://your-host`.

## Backups

| Task | Command | Notes |
|------|---------|-------|
| Create a backup | `python manage.py backup` | Writes `<data dir>/backups/parsifal-<timestamp>.tar.gz` |
| Create & prune old backups | `python manage.py backup --keep 10` | Keeps only the 10 newest archives in that folder |
| Restore a backup | `python manage.py restore --file <backup> --yes` | Restores database and PDFs; stop other processes first |

A backup is one `.tar.gz`: a copy of the database (SQLite's online backup API,
safe while the application runs), every study's PDF — from `files/` or from
the bucket — and a manifest with each file's checksum. `restore` checks the
checksums, backs up the current state first (`backups/before-restore-…`), then
replaces the database and writes back the PDFs that are missing; an old
`.sqlite3` backup restores the database alone. In Docker, `serve` takes a
backup before applying migrations (`PARSIFAL_BACKUP_KEEP`, default 10, are
kept).

One review at a time: **Review settings → Backups** backs it up (everything
of it, PDFs included) into a list kept on the server, to download, restore over
the review (what it has now is backed up first) or delete. A downloaded backup
becomes a new review in **New review → Import a review backup**, here or in
another Parsifal; people are matched by username (those without an account get
an inactive one) and AI agents come back as agents of the importer (the one
with that username, else a new one without keys).

## Updating

On start an instance backs up its database and runs the waiting migrations by
itself, so updating is one command: `make fly-update FLY_APP=...` (Fly.io),
`docker compose pull && docker compose up -d` (Docker) or `git pull`, `pip
install -r requirements/production.txt` and `sudo systemctl restart parsifal`
(native).

## E-mail

There is no SMTP. The password-reset e-mail (*Forgot your password?*) is
written to the log, where the administrator copies the link.
