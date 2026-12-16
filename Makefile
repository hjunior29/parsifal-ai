PYTHON ?= python
# Fly.io apps: put them in .fly.mk (not in git) once, e.g.
#   FLY_APP = meu-parsifal
#   LANDING_APP = parsif-al
#   FLY_ORG = personal       (fly orgs list; needed when you belong to several)
# or pass them: make fly-update FLY_APP=meu-parsifal.
-include .fly.mk
FLY_APP ?=
LANDING_APP ?=
FLY_ORG ?=
# Must match primary_region in deploy/fly.toml (fly platform regions).
FLY_REGION ?= iad
FLY_CONFIG ?= deploy/fly.toml
IMAGE ?= ghcr.io/hjunior29/parsifal-ai
SETTINGS ?= parsifal.settings.local

.PHONY: help build test cli-test run init backup docker-build docker-up docker-init docker-logs docker-update release \
        fly-setup fly-init fly-update fly-migrate fly-restart fly-stop fly-start fly-status fly-logs fly-ssh \
        fly-manage fly-backup fly-wake fly-ship landing-setup landing-update landing-ship

build:
	isort parsifal clients
	black parsifal clients
	flake8 parsifal clients
	./manage.py makemigrations --check --dry-run --settings=parsifal.settings.tests

test:
	$(PYTHON) manage.py test --settings=parsifal.settings.tests

cli-test:
	$(PYTHON) -m pytest -q clients/parsifal-cli

run:
	$(PYTHON) manage.py runserver --settings=$(SETTINGS)

# make init ARGS="--username admin --email you@example.org --token cli"
init:
	$(PYTHON) manage.py init $(ARGS) --settings=$(SETTINGS)

backup:
	$(PYTHON) manage.py backup --settings=$(SETTINGS)

docker-build:
	docker compose build

docker-up:
	docker compose up -d

# make docker-init ARGS="--username admin --token cli"
docker-init:
	docker compose run --rm parsifal init $(ARGS)

docker-logs:
	docker compose logs -f parsifal

docker-update: ## Docker: newest released image, then restart (migrations run on start)
	docker compose pull && docker compose up -d

# ── Release ───────────────────────────────────────────────────────────────────
# make release VERSION=3.0.1: tags main and pushes the tag; GitHub Actions tests, builds and publishes the image
# (and deploys to Fly.io when the repository has FLY_APPS and FLY_API_TOKEN).
release:
	@test -n "$(VERSION)" || { echo "Usage: make release VERSION=X.Y.Z"; exit 1; }
	@echo "$(VERSION)" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$$' || { echo "VERSION must be X.Y.Z"; exit 1; }
	@test "$$(git rev-parse --abbrev-ref HEAD)" = main || { echo "Release from main."; exit 1; }
	@test -z "$$(git status --porcelain)" || { echo "Commit or stash your changes first."; exit 1; }
	git fetch origin main --tags
	@test "$$(git rev-parse HEAD)" = "$$(git rev-parse origin/main)" || { echo "main differs from origin/main: push or pull first."; exit 1; }
	git tag -a "v$(VERSION)" -m "Parsifal $(VERSION)"
	git push origin "v$(VERSION)"
	@echo "Follow it: gh run watch \$$(gh run list -w Release -L 1 --json databaseId -q '.[0].databaseId')"

# ── Fly.io (see doc/16-self-hosting.md, "Option C") ──────────────────────────
fly-check:
	@test -n "$(FLY_APP)" || { echo "Set FLY_APP (in .fly.mk, or make $(MAKECMDGOALS) FLY_APP=meu-parsifal)"; exit 1; }

fly-setup: fly-check ## Fly: create the app, its volume and SECRET_KEY, then the first deploy
	flyctl apps create $(FLY_APP) $(if $(FLY_ORG),--org $(FLY_ORG))
	flyctl volumes create parsifal_data -a $(FLY_APP) -r $(FLY_REGION) -s 1 -y
	flyctl secrets set -a $(FLY_APP) --stage SECRET_KEY="$$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
	flyctl deploy -c $(FLY_CONFIG) -a $(FLY_APP) --ha=false
	@echo "Now: make fly-init FLY_APP=$(FLY_APP) USERNAME=<you>"

# make fly-init FLY_APP=meu-parsifal USERNAME=alice [EMAIL=...]: the administrator (password printed) and a CLI token.
fly-init: fly-check fly-wake
	@test -n "$(USERNAME)" || { echo "Usage: make fly-init FLY_APP=... USERNAME=alice [EMAIL=you@example.org]"; exit 1; }
	flyctl ssh console -a $(FLY_APP) -C "/app/bin/entrypoint.sh init --username $(USERNAME) $(if $(EMAIL),--email $(EMAIL)) --token cli"

# make fly-update FLY_APP=meu-parsifal [TAG=3.0.1]: the newest image (or that version); backup + migrations on boot.
fly-update: fly-check ## Fly: deploy the newest released image (TAG=X.Y.Z for a given one)
	flyctl deploy -c $(FLY_CONFIG) -a $(FLY_APP) --ha=false --image $(IMAGE):$(or $(TAG),latest)

# make fly-ship VERSION=3.2.0: no GitHub Actions — the image is built on Fly.io's remote builder from this checkout
# (what is committed or not) and deployed; the data stay on the volume, the boot backs up and migrates. Tagged
# registry.fly.io/$(FLY_APP):vX.Y.Z, which landing-ship deploys too.
fly-ship: fly-check ## Fly: build this checkout on Fly.io (no GitHub Actions) and deploy it, VERSION=X.Y.Z
	@test -n "$(VERSION)" || { echo "Usage: make fly-ship VERSION=X.Y.Z"; exit 1; }
	@# A copy of the config without its [build] image (GHCR's), so that Fly.io builds the Dockerfile instead.
	sed '/^\[build\]/,/^$$/d' $(FLY_CONFIG) > .fly-ship.toml
	flyctl deploy . -c .fly-ship.toml -a $(FLY_APP) --ha=false --remote-only --dockerfile Dockerfile \
		--build-arg PARSIFAL_VERSION=$(VERSION) --image-label v$(VERSION); status=$$?; rm -f .fly-ship.toml; exit $$status

fly-migrate: fly-check fly-wake ## Fly: run waiting migrations now (the boot already does it, after a backup)
	flyctl ssh console -a $(FLY_APP) -C "/app/bin/entrypoint.sh manage migrate --noinput"

fly-restart: fly-check fly-wake ## Fly: restart the machine
	flyctl apps restart $(FLY_APP)

fly-stop: fly-check ## Fly: stop the machine now (the next request starts it again)
	flyctl machine list -a $(FLY_APP) -q | xargs -n1 flyctl machine stop -a $(FLY_APP)

fly-start fly-wake: fly-check ## Fly: start the machine and wait for its health check
	@flyctl machine list -a $(FLY_APP) -q | xargs -n1 flyctl machine start -a $(FLY_APP) --wait >/dev/null 2>&1 || true

fly-status: fly-check ## Fly: machine, image version and health
	flyctl status -a $(FLY_APP)

fly-logs: fly-check ## Fly: follow the logs (password-reset links show up here)
	flyctl logs -a $(FLY_APP)

fly-ssh: fly-check fly-wake ## Fly: a shell on the machine
	flyctl ssh console -a $(FLY_APP)

# make fly-manage FLY_APP=... CMD="changepassword alice"
fly-manage: fly-check fly-wake
	flyctl ssh console -a $(FLY_APP) -C "/app/bin/entrypoint.sh manage $(CMD)"

fly-backup: fly-check fly-wake ## Fly: take a backup on the volume and download it to ./backups
	@mkdir -p backups
	flyctl ssh console -a $(FLY_APP) -C "/app/bin/entrypoint.sh manage backup --output /data/backups/download.tar.gz"
	flyctl ssh sftp get -a $(FLY_APP) /data/backups/download.tar.gz "backups/$(FLY_APP)-$$(date +%Y%m%d-%H%M%S).tar.gz"
	flyctl ssh console -a $(FLY_APP) -C "rm -f /data/backups/download.tar.gz"

# ── Fly.io landing (deploy/fly.landing.toml: the cover page, no volume) ─────
landing-check:
	@test -n "$(LANDING_APP)" || { echo "Set LANDING_APP (in .fly.mk, or make $(MAKECMDGOALS) LANDING_APP=parsif-al)"; exit 1; }

landing-setup: landing-check ## Fly landing: create the app and SECRET_KEY, then the first deploy
	flyctl apps create $(LANDING_APP) $(if $(FLY_ORG),--org $(FLY_ORG))
	flyctl secrets set -a $(LANDING_APP) --stage SECRET_KEY="$$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
	flyctl deploy -c deploy/fly.landing.toml -a $(LANDING_APP) --ha=false

landing-update: landing-check ## Fly landing: deploy the newest released image
	flyctl deploy -c deploy/fly.landing.toml -a $(LANDING_APP) --ha=false --image $(IMAGE):$(or $(TAG),latest)

landing-ship: landing-check fly-check ## Fly landing: deploy the image fly-ship built, VERSION=X.Y.Z
	@test -n "$(VERSION)" || { echo "Usage: make landing-ship VERSION=X.Y.Z"; exit 1; }
	flyctl deploy -c deploy/fly.landing.toml -a $(LANDING_APP) --ha=false --image registry.fly.io/$(FLY_APP):v$(VERSION)

help: ## This help
	@grep -hE '^[a-zA-Z0-9._ -]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'
