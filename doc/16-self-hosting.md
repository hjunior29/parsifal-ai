# 16 — Self-hosting

A Parsifal instance is **one process and one directory**, on Docker, natively
or on Fly.io: Django served by
gunicorn (static files through WhiteNoise) and a data directory holding the
SQLite database, the studies' PDFs and backups. No PostgreSQL, Redis, nginx or
workers are required. The PDFs may go to an S3-compatible bucket instead
(see [Full texts](#full-texts-pdfs)).

## Option A — Docker (recommended)

```bash
git clone https://github.com/hjunior29/parsifal-ai.git && cd parsifal-ai
cp .env.example .env            # set SECRET_KEY (python -c "import secrets; print(secrets.token_urlsafe(50))")
docker compose build
docker compose run --rm parsifal init --username alice --email you@example.org --token "my laptop"
docker compose up -d            # http://localhost:8000
```

- `init` applies migrations, loads the default digital libraries, creates the
  administrator (prints a random password unless `--password` is given) and,
  with `--token NAME`, prints an API token for the CLI/MCP clients.
- `serve` (the container's default command) runs `migrate` and
  `load_default_sources` on every start — with a `backup` first when
  migrations are waiting (the newest `PARSIFAL_BACKUP_KEEP`, default 10, are
  kept) —, then gunicorn
  (`GUNICORN_WORKERS`, default 2; `GUNICORN_TIMEOUT`, default 120).
- The `./data` directory is mounted at `/data` (`PARSIFAL_DATA_DIR`). Back it
  up, or use `docker compose run --rm parsifal manage backup`.
- Other management commands: `docker compose run --rm parsifal manage <command>`.
- Change the published port with `PARSIFAL_PORT=8080 docker compose up -d`.

### Behind HTTPS

Put a reverse proxy (Caddy, nginx, Traefik) in front of port 8000 and set in
`.env`:

```
PARSIFAL_HTTPS=True                          # secure cookies, HSTS, HTTPS redirect
ALLOWED_HOSTS=parsifal.example.org
CSRF_TRUSTED_ORIGINS=https://parsifal.example.org
```

The proxy must forward `X-Forwarded-Proto` (the settings read
`SECURE_PROXY_SSL_HEADER`). Without `PARSIFAL_HTTPS` the instance works on
plain HTTP for a trusted network.

### E-mail

There is no SMTP. The only e-mail Parsifal writes is the password reset
(*Forgot your password?* on the login page), and it goes to the log
(`docker compose logs parsifal`, `journalctl -u parsifal`, `fly logs`), where
the administrator copies the link. The administrator can also change any
password at `/admin/` or with `manage.py changepassword <user>`.

## Option B — native (no Docker)

The same start-up as the container (`bin/entrypoint.sh serve`: backup when
migrations wait, migrate, default sources, gunicorn), run by systemd. Needs
Python ≥ 3.12 and git.

```bash
sudo useradd --system --home /opt/parsifal --shell /usr/sbin/nologin parsifal
sudo mkdir -p /opt/parsifal /var/lib/parsifal && sudo chown parsifal: /opt/parsifal /var/lib/parsifal
sudo -u parsifal git clone https://github.com/hjunior29/parsifal-ai.git /opt/parsifal/app
sudo -u parsifal python3 -m venv /opt/parsifal/venv
sudo -u parsifal /opt/parsifal/venv/bin/pip install -r /opt/parsifal/app/requirements/production.txt

sudo -u parsifal cp /opt/parsifal/app/.env.example /opt/parsifal/app/.env
sudo -u parsifal chmod 600 /opt/parsifal/app/.env
#   edit .env: SECRET_KEY, DEBUG=False, ALLOWED_HOSTS (and the HTTPS lines below)

cd /opt/parsifal/app && sudo -u parsifal env DJANGO_SETTINGS_MODULE=parsifal.settings.production \
  PARSIFAL_DATA_DIR=/var/lib/parsifal /opt/parsifal/venv/bin/python manage.py \
  init --username alice --email you@example.org --token "my laptop"

sudo cp deploy/systemd/parsifal.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now parsifal
journalctl -u parsifal -f                      # logs (and the password-reset e-mails)
```

The unit (`deploy/systemd/parsifal.service`) binds gunicorn to `127.0.0.1:8000`
for a reverse proxy on the same machine, sets `PARSIFAL_COLLECTSTATIC=True` so
static files are collected on every start, and lets the service write only to
`/var/lib/parsifal`. Change the paths in it if you install elsewhere. Run other
management commands the same way as `init` above (`backup`, `restore`,
`create_api_token`).

## Option C — Fly.io (no server of your own)

[`deploy/fly.toml`](../deploy/fly.toml) runs the released image on one small
machine, with the database and the PDFs on a volume and HTTPS at
`https://<app>.fly.dev`. The machine **stops after a few minutes without
requests** and the next request starts it again in a few seconds, so mostly
the volume is billed. Nothing is built on Fly: GitHub Actions builds the image
(`ghcr.io/hjunior29/parsifal-ai`) when a version is tagged.

With [`flyctl`](https://fly.io/docs/flyctl/install/) installed and logged in
(`fly auth login`), from this repository:

```bash
printf 'FLY_APP = meu-parsifal\nLANDING_APP = parsif-al\n' > .fly.mk   # once: the Makefile reads it (not in git)
make fly-setup                    # app, 1 GB volume in iad, SECRET_KEY, first deploy
make fly-init USERNAME=alice      # administrator (password printed) + CLI token
```

Without `.fly.mk`, pass `FLY_APP=...` to each command.

- `https://<app>.fly.dev` works with no configuration (the settings read
  `FLY_APP_NAME`). For a custom domain: `fly certs add parsifal.example.org -a
  <app>`, then `fly secrets set -a <app> ALLOWED_HOSTS=parsifal.example.org
  CSRF_TRUSTED_ORIGINS=https://parsifal.example.org`.
- One machine only (`--ha=false`): SQLite lives on one volume.
- Region `iad` (Virginia): Fly.io deprecated `gru` (São Paulo) for new
  resources, and iad is the closest of the current ones (`fly platform regions`).
  Change it with `FLY_REGION` and `primary_region` together.
- Several Fly organizations: add `FLY_ORG = <slug>` to `.fly.mk` (`fly orgs list`).
- Backups: Fly keeps daily snapshots of the volume (`snapshot_retention`, 5
  days); `make fly-backup FLY_APP=...` downloads a full backup to `./backups/`.
- The password-reset links show up in `make fly-logs FLY_APP=...`.
- Any management command: `make fly-manage FLY_APP=... CMD="changepassword alice"`.
- The commands that need the machine (`fly-init`, `fly-manage`, `fly-backup`,
  `fly-ssh`) start it first if it is stopped.

### A landing on Fly.io

[`deploy/fly.landing.toml`](../deploy/fly.landing.toml) serves the cover page
for visitors from the same image: 256 MB, **no volume** (each boot starts with
an empty database, nobody has an account), auto stop. A fresh boot copies the
migrated empty database built into the image (`/app/seed.sqlite3`) instead of
running every migration, so it takes about a second.

```bash
make landing-setup                # app, SECRET_KEY, first deploy
make landing-update               # newest image
```

### Custom domains

```bash
fly certs add app.parsifal.example.org -a meu-parsifal     # prints the DNS records to create
fly secrets set -a meu-parsifal ALLOWED_HOSTS=app.parsifal.example.org \
  CSRF_TRUSTED_ORIGINS=https://app.parsifal.example.org
```

## Updating

Every update replaces only the application: the database and the PDFs stay in
the data directory, and **on start the instance backs up the database and runs
the waiting migrations** by itself (`bin/entrypoint.sh serve`, in all three
options). So an update is one command, and it never needs a separate migrate.

**1. Publish a version** (from `main`, everything pushed):

```bash
make release VERSION=3.0.1      # tags v3.0.1 and pushes it
```

GitHub Actions (`.github/workflows/release.yml`) runs the tests, builds the
image, boots it once (init, serve, `/health`, the API) and only then pushes it
as `3.0.1`, `3.0` and `latest`, and opens a GitHub Release.

**2. Update the instance:**

```bash
make fly-update                                   # Fly.io: newest image (TAG=3.0.0 for an older one)
make landing-update                               # Fly.io landing
make docker-update                                # Docker: docker compose pull && up -d
git pull && pip install -r requirements/production.txt && sudo systemctl restart parsifal   # native
```

To skip step 2 on Fly.io, let the release deploy it: in the repository's
*Settings → Secrets and variables → Actions*, add the variable `FLY_APPS`
(`meu-parsifal parsif-al:deploy/fly.landing.toml`: an app, or app:config) and
the secret `FLY_API_TOKEN`
(`fly tokens create deploy -a meu-parsifal`, or an organization token for
several apps). From then on `make release` publishes **and** updates.

Day-to-day on Fly.io (`make help` lists them):

| Command | What it does |
|---------|--------------|
| `make fly-update` | deploy the newest image: backup, migrations, restart |
| `make fly-ship VERSION=X.Y.Z` · `make landing-ship VERSION=X.Y.Z` | without GitHub Actions: build this checkout on Fly.io's remote builder and deploy it (the landing reuses that image, `registry.fly.io/<FLY_APP>:vX.Y.Z`) |
| `make fly-migrate` | run waiting migrations now |
| `make fly-restart` | restart the machine |
| `make fly-stop` / `make fly-start` | turn it off now / on now |
| `make fly-status` / `make fly-logs` | state and running version / logs |

**Going back:** `make fly-update FLY_APP=... TAG=<previous>` (Docker:
`PARSIFAL_TAG=<previous> docker compose up -d`), then restore the backup the
update took (`/data/backups/`): a database migrated by the newer version may
not suit the older one.

## Reverse proxy and HTTPS

Both options listen on port 8000. Ready-made examples, for either option:

- `deploy/Caddyfile` — Caddy, certificates obtained and renewed automatically.
- `deploy/nginx.conf` — nginx with certbot certificates.

With Docker behind a proxy on the same host, publish the port on loopback
only: `PARSIFAL_BIND=127.0.0.1` in `.env`.

## Environment variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `SECRET_KEY` | insecure placeholder | **Required** for any reachable instance; `init` warns when missing. |
| `DEBUG` | `True` (`False` in Docker) | Never `True` on a reachable instance. |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost` (`*` in Docker) | Comma-separated host names. |
| `PARSIFAL_DATA_DIR` | `./data` (`/data` in Docker) | Database, the studies' PDFs (`files/`), backups. |
| `PARSIFAL_STATIC_ROOT` | `<data dir>/static` (`/app/staticfiles` in Docker) | Collected static files served by WhiteNoise. |
| `COMPRESS_ENABLED` | `False` | django-compressor bundling; off so WhiteNoise serves the collected files as they are. |
| `DATABASE_URL` | `sqlite:///<data dir>/parsifal.sqlite3` | Only SQLite is supported. |
| `PARSIFAL_ALLOW_SIGNUP` | `False` | Open registration. |
| `PARSIFAL_HTTPS` | `False` | Secure cookies, HSTS, SSL redirect (production settings). |
| `CSRF_TRUSTED_ORIGINS` | empty | Needed when the public origin differs from the host Django sees. |
| `GUNICORN_WORKERS`, `GUNICORN_TIMEOUT`, `BIND`, `PORT` | `2`, `120`, `0.0.0.0`, `8000` | `bin/entrypoint.sh serve` (Docker and systemd). |
| `PARSIFAL_COLLECTSTATIC` | `False` (`True` in the systemd unit) | Collect static files on start (native installs). |
| `PARSIFAL_BIND`, `PARSIFAL_PORT` | `0.0.0.0`, `8000` | Docker Compose: the host address and port published. |
| `FLY_APP_NAME` | set by Fly.io | Adds `<app>.fly.dev` to `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`. |
| `PARSIFAL_VERSION` | the image's tag | The version shown in the footer; set by the Release workflow. |
| `PARSIFAL_PDF_MAX_MB` | `50` | Largest PDF accepted per study, and largest file per manuscript version. |
| `PARSIFAL_REVIEW_BACKUPS_KEEP` | `10` | Backups kept per review (Review settings → Backups). |
| `PARSIFAL_BACKUP_KEEP` | `10` | Docker: instance backups kept when `serve` takes one before migrations. |
| `PARSIFAL_FILES_BUCKET` | empty | Keep the PDFs in this S3-compatible bucket instead of `<data dir>/files`. |
| `AWS_ENDPOINT_URL_S3`, `AWS_REGION` | empty | The bucket's endpoint and region (Tigris: `https://fly.storage.tigris.dev`, `auto`). |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | empty | The bucket's credentials, read by boto3 (never stored in the settings). |
| `PARSIFAL_FILES_PREFIX`, `PARSIFAL_FILES_LINK_SECONDS` | empty, `300` | Folder inside the bucket; how long a link to a PDF lasts. |

## Full texts (PDFs)

Each study may have one PDF (the *Full text* tab of the study, or
`parsifal article pdf upload`). By default the files are kept in
`<data dir>/files/`, a folder that is never served directly: the browser reads
a PDF through a route that checks the reader is a member of the review.

To keep them in a bucket (Tigris, Cloudflare R2, MinIO, AWS S3), set
`PARSIFAL_FILES_BUCKET` and the `AWS_*` variables above. The Docker image and
`requirements/production.txt` include the client (`requirements/s3.txt`); a
plain-Python install for development needs `pip install -r requirements/s3.txt`.
The bucket stays private: the browser is sent to a signed link that expires
after `PARSIFAL_FILES_LINK_SECONDS`, and the API streams the file. Changing
where the files live does not move the existing ones — copy them over first
(same keys, under `PARSIFAL_FILES_PREFIX`).

## Backups and restore

```bash
python manage.py backup                      # <data dir>/backups/parsifal-YYYYmmdd-HHMMSS.tar.gz
python manage.py backup --keep 10            # then keep the 10 newest parsifal-<timestamp>.tar.gz of that folder
python manage.py backup --output /mnt/nas/parsifal.tar.gz
python manage.py restore --file backups/parsifal-20261015-120000.tar.gz --yes
```

A backup is one `.tar.gz` with `parsifal.sqlite3` (SQLite's online backup API
through a dedicated connection, so it is safe while the application is
running, WAL mode), `files/` (every stored file — the studies' PDFs — from
`<data dir>/files/` or downloaded from the bucket) and `manifest.json` (format,
date, the last migration of each app, each file's sha256). `restore` checks
every file against the manifest, takes a backup of the current state first
(`backups/before-restore-<timestamp>.tar.gz`), replaces the live database and
writes back the files that are missing (files are keyed by a random name and
never change, so those present are kept). Stop other processes first. A backup
from before (`.sqlite3`) still restores the database alone.

## Connecting agents

Create a key in Settings → API keys — for an agent (one per AI: Claude Code,
Codex, …; it works on all your reviews and its decisions are its own) or
acting as yourself; `init --token` and `manage.py create_api_token --user
admin` print one that acts as the user — then follow
[15-cli-and-mcp.md](15-cli-and-mcp.md):

```bash
pip install -e "clients/parsifal-cli[mcp]"
export PARSIFAL_URL=http://localhost:8000 PARSIFAL_TOKEN=pfl_...
claude mcp add parsifal -e PARSIFAL_URL=$PARSIFAL_URL -e PARSIFAL_TOKEN=$PARSIFAL_TOKEN -- parsifal-mcp
```

## Security checklist

- Unique `SECRET_KEY`; `DEBUG=False`; explicit `ALLOWED_HOSTS`.
- `PARSIFAL_HTTPS=True` behind TLS; keep sign-up closed unless needed.
- Keys are hashed at rest and created only in the browser (a key cannot make
  keys); revoke them, or deactivate the agent, in Settings → API keys when a
  machine is retired.
- Nothing under the data directory is served as is: PDFs go through a route
  that checks review membership (or a signed bucket link that expires). The
  `/admin/` site is available to superusers — protect it at the proxy if
  exposed to the internet.
- Restrict the data directory's permissions; it contains everything.
