# Architecture Decision Records

Decisions taken for the `parsifal-ai` fork, in the order they were made.
Format: context → decision → consequences. Dates are when the decision was
recorded.

---

## ADR-001 — SQLite is the only supported database

**Date:** 2026-10-15 · **Status:** accepted

**Context.** Upstream runs on PostgreSQL 12. The fork targets a single
self-hosted instance (one researcher or a small team). The owner has
independent reasons not to run PostgreSQL. The code has no Postgres-specific
constructs; all 87 migrations apply on SQLite and the 75 existing tests pass
on it unchanged (verified 2026-10-15).

**Decision.** `DATABASE_URL` defaults to a SQLite file inside a configurable
data directory (`PARSIFAL_DATA_DIR`, default `./data/`). PostgreSQL support is
not maintained or tested; `psycopg2-binary` is removed from requirements.

**Consequences.**
- Enable WAL mode and a busy timeout at connection time (SQLite + gunicorn
  workers); avoid long write transactions in imports (batch commits).
- Add DB constraints the code relied on Postgres-less `get_or_create` for
  (see known issues D4) — they work the same in SQLite.
- CI drops the PostgreSQL service.
- Anything needing vector search (future AI features) uses a separate store
  or `sqlite-vec`; not a reason to bring Postgres back.

---

## ADR-002 — API-first: JSON API with thin CLI and MCP clients

**Date:** 2026-10-15 · **Status:** accepted

**Context.** Coding agents (Claude Code, Codex, …) must operate the whole
system — create reviews, edit protocols, import studies, classify, assess,
extract, export. Options considered: (a) an HTTP API with thin CLI/MCP
clients; (b) an in-process CLI using the ORM directly (Django management
commands) with a stdio MCP wrapper; (c) MCP only.

**Decision.** (a). A versioned JSON API (`/api/v1/`) implemented with
**django-ninja** over a new **service layer**. The `parsifal` CLI and the MCP
server are thin clients of that API; one CLI command ≙ one MCP tool ≙ one API
operation, generated from the same operation registry so parity is enforced
by tests.

**Consequences.**
- Works whether the agent runs on the same machine or remotely; the web UI
  and the API share the service layer, so behaviour cannot drift.
- Requires authentication for agents → ADR-004.
- The CLI/MCP package can have its own Python requirement (≥ 3.10 for the
  `mcp` SDK) independent of the server (ADR-005).
- django-ninja chosen over DRF for Pydantic schemas (reusable by the clients),
  automatic OpenAPI, and smaller surface; it supports Django 4.2 / Python 3.10.

---

## ADR-003 — Remove public-SaaS and social features

**Date:** 2026-10-15 · **Status:** accepted

**Context.** `blog`, `help` (CMS), `activities` (follow/feed), reCAPTCHA,
Google Analytics and Sentry exist to run parsif.al as a public service. They
add code, dependencies and templates with no value for a self-hosted
instance and would need to be documented and tested.

**Decision.** Remove `blog`, `activities`, `help` (replaced by this `doc/`
folder and a static help link), `core.Media`, reCAPTCHA, Google Analytics and
Sentry. Keep `invites` (co-authorship) with e-mail optional, keep `library`,
keep `accounts`/`authentication` with public sign-up disabled by default.

**Consequences.**
- Smaller diff to maintain; harder to merge upstream changes touching those
  apps (acceptable — upstream is low-activity).
- `Profile` follower helpers, `core.home` feed, `reviews.views.reviews`
  follower counts, and `invites.SendInviteForm` contacts must be adapted.
- Database: tables of removed apps are dropped by a migration before the apps
  leave `INSTALLED_APPS`; since the fork starts from empty databases, a reset
  of migrations is acceptable but not required.

---

## ADR-004 — Single admin created at setup; agents authenticate with API tokens

**Date:** 2026-10-15 · **Status:** accepted

**Context.** Self-hosted instance; no public sign-up. Agents need credentials
that are easy to provision and revoke.

**Decision.** `parsifal init` (management command) creates the database,
loads default sources and creates the admin user. Users (admin, co-authors)
generate **personal API tokens** (`ApiToken` model: hashed token, name,
created, last used, revoked). The API accepts `Authorization: Bearer <token>`
and acts **as that user**, so the existing author/co-author rules apply
unchanged. Session auth remains for the web UI. Additional users are created
by the admin (UI/CLI), or by enabling sign-up via a setting.

**Consequences.**
- No new permission model; `Review.is_author_or_coauthor` stays the single
  source of truth.
- Tokens are shown once; stored hashed (SHA-256).
- CLI/MCP read the token from `PARSIFAL_TOKEN` / config file.

---

## ADR-005 — Python 3.10 as the minimum runtime; Django 4.2 kept for now

**Date:** 2026-10-15 (amended the same day) · **Status:** accepted

**Context.** Python 3.9 reached end-of-life in October 2025; Django 4.2 LTS
support ended April 2026. The Python `mcp` SDK requires ≥ 3.10. The initial
decision was to leave the runtime untouched; the maintainer then asked for the
3.9 → 3.10 upgrade to be done immediately if cheap. It is: the code uses no
removed APIs, Django 4.2 supports Python 3.8–3.12, and the suite is small.

**Decision.** Minimum Python is **3.10** (`requires-python >= 3.10` in
`pyproject.toml`, tox env `py310`, CI on 3.10). Django stays on 4.2 for now.
The CLI/MCP client package shares the same minimum.

**Consequences.**
- Server and clients can use `match`, `X | Y` unions and `zoneinfo`.
- Moving to 3.12 later is a configuration change (tox, CI, Dockerfile).
- Django 5.x upgrade remains an optional phase.

**Amendment (2026-12-14).** Before the first production deploy Django moved to
**5.2 LTS** (5.2.20): 4.2.28 had open advisories, several fixed only in 5.x.
It needed django-compressor 4.7.0 (4.1 imports `get_storage_class`, removed in
Django 5.1) and one test that matched a `<select>` tag exactly (Django 5 adds
`aria-describedby` for help text). requests moved to 2.34.2 for the same reason.

The server runtime moved to **Python 3.12** at the same time (Dockerfile, tox,
CI): 3.10 reached end-of-life in October 2026, and django-compressor 4.7
requires ≥ 3.11. The CLI/MCP client keeps `requires-python >= 3.10`: it does
not import Django.

The same day SMTP was removed: with sign-up closed and no invites (ADR-008) the
only e-mail left was the password reset, which now always goes to the log.

---

## ADR-006 — Support both SLR (Kitchenham & Charters 2007) and SMS (Petersen et al. 2015)

**Date:** 2026-10-15 · **Status:** accepted (design only; implementation later)

**Context.** Parsifal implements the SLR process. The owner's research also
needs **systematic mapping studies**, which differ in research questions,
search breadth, optional quality assessment, classification schemes
(facets), and visualisation (bubble plots).

**Decision.** Add a `Review.review_type` (`slr` | `mapping`) that switches
which steps are required and which artefacts are offered, and add the
mapping-specific entities (classification schemes/facets with categories,
per-article classifications, facet×facet aggregations) as additions to the
existing model rather than a parallel model. Details in
[10-methodology.md](10-methodology.md).

**Consequences.**
- Existing SLR behaviour is the default; nothing changes for current data.
- Quality assessment becomes optional for mapping reviews (it is already
  effectively optional in the code).
- Both guideline texts are indexed in the local code-rag instance
  (`kitchenham-2007`, `petersen-2015`) for consultation during development.

---

## ADR-007 — Documentation lives in `doc/`, in English

**Date:** 2026-10-15 · **Status:** accepted

Project documentation (this folder) is written in English, in Markdown, one
topic per file, indexed from `doc/README.md`. Code comments and identifiers
are English. Conversation with the maintainer may be in Portuguese; artefacts
are not.

---

## ADR-008 — Second trimming round: no public profiles, no invites, no transfer, no Scopus

**Date:** 2026-10-16 · **Status:** accepted

**Context.** After phases 0–9 the maintainer reviewed the remaining inherited
features and judged several of them unnecessary for a self-hosted instance
used by one researcher plus a few collaborators and agents.

**Decision.** Remove: e-mail invitations (replaced by a "Manage access" page
where the main author adds existing accounts by username; superseded by
agent accounts, see below), ownership
transfer (UI, service, API, CLI), the Scopus/Elsevier search integration,
profile pictures, the public profile fields (public e-mail, location, URL,
institution), the public `/<username>/` page (now the logged-in user's own
review list only) and the never-functional "Published reviews" panel, and
the advertised but untranslated pt-br language. Keep: the `library` app,
sitemaps/About/Support, password reset by e-mail.

**Consequences.** `django.contrib.sites`, `Pillow` and the `invites` app are
gone; upstream databases keep orphan `invites_*` tables and the removed
`auth_profile` columns are dropped by `authentication.0011`. Accounts are
created by administrators (admin site, API, CLI); agents get their own account
and are added as co-authors.

## Agents are co-authors created from the review (superseded: agents belong to people, see the end)

**Context.** Actions through the API, CLI and MCP should not be attributed to
the human, and there is only one human (created by `init`); "adding an
existing account" made no sense.

**Decision.** The main author creates an AI agent from *Manage access* (or
`agents_create`): a new account (`ReviewAgent`, unusable password, username
`agent-<name>`) that belongs to that review, is a co-author, and gets a token
shown once. Adding an existing account by username was removed from the web,
API (`members_add`/`members_remove`), CLI and MCP. Agents cannot manage
agents. Deleting an agent is permanent and deletes the account with its
tokens, decisions, quality assessments and extracted data (those FKs cascade);
imported studies and classifications stay, with the author cleared. Deleting
the review deletes its agents.

**Consequences.** Migration `reviews.0041`. The decision count, quality
assessments and extractions of an agent are shown before deleting it.

## AI screening with Jev (phases 1 and 2 of study selection)

**Context.** Helder screens in two phases: first remove the studies that meet
an exclusion criterion, then judge the rest against the inclusion criteria.
Jev (TypeSafe) is a hosted decision model that returns a probability per
allowed answer, cheap and fast enough to run over every title and abstract.
Its known weaknesses (first-option bias, overconfidence when information is
missing, sensitivity to wording) are documented in the analysis Helder
reviewed (Akita, 2026-10-03).

**Decision.**
- Web first: *Exclude with AI* on the study selection page opens a window
  prefilled from the review; the context fields are editable per run, the
  exclusion criteria, the task, the rules and the study fields are not (the
  request became an editable template on 2026-10-20, see below).
- One reviewer (Jev), no second model. Per study, title + keywords + abstract
  only; one `choice` question (criteria + `none`) asked in three rotated
  orders in the same request and averaged (until 2026-10-20: now asked once,
  see the last section). Reject when
  `1 − p(none) ≥ threshold` (default 0.9), with the most probable criterion;
  otherwise leave the study unclassified for the next phase.
- Every run is made in the name of a **reviewer** chosen when it starts
  (2026-10-19, replacing a dedicated "Jev" agent): the main author may pick
  any member, anyone else only themselves (until 2026-11-27: since then any
  member may pick any member, so an agent can run the screening of another
  agent, and may undo such a run; `started_by` keeps who started it, and
  History shows it). The run records the reviewer's
  `StudyDecision` for every study it sends (nothing is skipped): R with the
  criterion, or U "no exclusion criterion". Recording the U decisions is what
  makes two reviewers comparable (kappa, unanimous consolidation).
- The studies sent are chosen by **status** (2026-10-19): any mix of U, R, A,
  D, default R + U. At first a run sent only U plus the reviewer's own earlier
  rejections, so the first reviewer's rejections never reached a second one and
  their agreement compared only the studies the first had kept (kappa 0). The
  study's status follows the decision only when it was U or rejected by the
  same reviewer; accepted studies, duplicates and studies rejected by someone
  else keep theirs, so screening as a second reviewer (e.g. another model)
  never undoes the first one. A study changed by someone else meanwhile is
  left alone (`ScreeningResult.previous_status`).
  The run log (`ScreeningRun`, `ScreeningResult`) keeps every answer and the
  parameters snapshot.
- The model is chosen per run from Jev's own list (`GET /v1/models`, asked
  when the window or Settings → Integrations opens); the default is saved per
  user.
- The API key is per user in *Settings → Integrations*
  (`accounts.Integration`), encrypted at rest with a key derived from
  `SECRET_KEY` (it must be readable to be sent to Jev, so it cannot be
  hashed like Parsifal's own API tokens), never rendered back.
- Since 2026-11-28 a review's runs use its **main author's** key and default
  model, whoever starts them (until then: the caller's), so agents and
  co-authors need no key of their own. Not one key for the whole instance:
  any account could then spend it, in reviews of its own too (an invitation
  creates an account even with sign-up closed); the main author decides who
  is in the review. No migration: only whose `Integration` is read changed.
  `JEV_API_URL` can point to a compatible server.
- The browser drives the run in steps of 8 studies (4 concurrent requests),
  so there is no task queue; the client retries 429/5xx/529 with backoff.
- A run cannot be stopped (2026-10-19). An interruption (page closed,
  connection lost, Jev refusing the key or unavailable) leaves it running with
  its remaining studies and `error`; the window offers **Continue** (stepping
  it again, same parameters) unless a step ran in the last 30 s
  (`last_step_at`, driven elsewhere). Starting a new run discards it. The
  cancel operation was removed from the web, API, CLI and MCP.
- **Include with AI** (phase 2, 2026-10-19), a run `phase` next to the
  exclusion one, with the same window, reviewer, model, statuses (default
  U + A) and continuation. A study must meet *every* inclusion criterion, which
  one choice question cannot express (it picks one option), so each criterion
  gets its own **yes/no** question (Jev's `noul`, which its documentation
  recommends for checking independent conditions), asked with its yes and no
  descriptions in both orders (asked once since 2026-10-20). The first version had a third answer, "unclear";
  Helder dropped it the same day: it gave the model an escape that diluted
  p(meets) and could be read in more than one way, while the probability
  already shows doubt. Accept when the **lowest** p(meets) reaches the
  **threshold** (an average would let a criterion clearly met make up for a
  weak one); otherwise the reviewer's decision is unclassified (outcome
  `undecided`) and the study is left to the reviewers. **Include with AI never
  rejects** (Helder, same day): excluding is phase 1's job, so phase 2 only
  looks for what to include. That also makes it the mirror of phase 1 for
  agreement: exclusion screens R + U and only rejects; inclusion screens A + U
  and only accepts, so a second AI reviewer (another model or parameters)
  screens the same studies and Cohen's kappa compares like with like. How the
  undecided studies are settled (by hand or otherwise) is left for later; their
  comment keeps Jev's p(meets) per criterion. The window is the exclusion one
  with one threshold (0.5–0.99, default 0.9). The status rule mirrors
  exclusion: it changes unclassified studies and those this reviewer accepted;
  rejected studies are never touched. Before that, for a few hours, inclusion
  had a separate accept and reject threshold (the reject one down to
  1 − accept); runs made then keep `accept_threshold` and
  `reject_threshold` in their parameters. The decision replaces the reviewer's
  phase-1 decision (same stage), so agreement compares the reviewer's last
  word. Amended 2026-10-28: each inclusion criterion's threshold goes from
  0.01 to 0.99 (exclusion keeps 0.5–0.99). Inclusion never rejects, so a lower
  threshold only accepts on a weaker yes; below 0.5, exclusion would reject
  studies Jev finds more likely to stay.

**Consequences.** Migrations `accounts.0002`, `accounts.0003` (encrypted key), `reviews.0042`, `reviews.0043`
(reviewer, no agent kind), `reviews.0044` (`last_step_at`), `reviews.0045` (`phase`, `p_include`, outcomes
`included` and `undecided`). The API, CLI and
MCP mirror the web one to one (`jev_integration_*`, `ai_screening_*`); runs use
the Jev key of the caller (of the main author since 2026-11-28, see above). The CLI command `ai-screening run` and the MCP tool
`parsifal_ai_screening_run` loop over the steps like the web page does.
Thresholds should be checked against the reviewer's own decisions before
relying on them.


## Full texts: one PDF per study, in a private folder or an S3-compatible bucket

**Context.** Helder wants the whole analysis inside Parsifal, so the accepted
studies' PDFs should live next to them. Storage must stay simple: a folder
when the instance runs locally, an object store such as Tigris when it runs in
the cloud. The PDFs are copyrighted and private to the review.

**Decision.** `Article.pdf` points at a generic `core.StoredFile` row (key in
the storage, uploaded name, size, SHA-256, uploader). One PDF per study, any
status may have one; no automatic fetching by DOI. Files live in the "files"
storage: `FileSystemStorage` at `<data dir>/files`, or django-storages'
`S3Storage` when `PARSIFAL_FILES_BUCKET` is set (private bucket, SigV4 links
that expire, credentials read by boto3 from the environment and never put in
the settings). The study window gets a *Full text* tab that frames the PDF
with the browser's own viewer and opens it in a new tab; that route checks
review membership and sends the file (folder) or redirects to a signed link
(bucket). The API streams the file in both cases, so clients need no redirect
handling. The `/media/` route, which served anything under `MEDIA_ROOT`
without a login, was removed: nothing public is uploaded any more.

**Consequences.** Migrations `core.0004` and `reviews.0046`;
`requirements/s3.txt` (part of `production.txt`, so of the Docker image).
Operations `articles_pdf_upload`, `articles_pdf_download`,
`articles_pdf_delete` (CLI `article pdf upload|download|delete`). Attaching a
PDF saves only `pdf`, keeping `updated_by`, which AI screening uses to decide
which statuses a run may change. `manage.py backup` copied only the database
then; since 2026-10-28 it writes the database and the files in one `.tar.gz`. Switching between
folder and bucket does not move existing files. The unused jQuery File Upload
plugin and the commented-out "Files" tab were removed.

## Starred studies: one shared mark per study in the review

**Context.** Helder wants to mark studies and come back to them. The mark
belongs to the review — whoever sets it (him or an agent), the study is
starred in that review — unlike a future personal favourite in the library
("I like this paper"), which is another feature.

**Decision.** `Article.starred_at` and `starred_by`: one star per study,
independent of its status; starring again keeps who starred it first; anyone
in the review unstars it; `updated_by` is left alone (AI screening relies on
it). On the study list the star is a column of its own next to the checkbox,
far from the Status column, and the filter is a star button with the count
attached to the search box — the "Show" radios stay statuses only. Clicking
the column header sorts starred first. The study window shows the star in its
title, away from the study's fields. No bulk star: starring is a judgement on
one study, so the Action menu (statuses, removal) does not offer it, nor does
the API (`articles_star`, `articles_unstar`, `starred` filter on
`articles_list`).

**Consequences.** Migration `reviews.0047`. The study rows are rendered by one
template (`partial_conducting_article_row.html`) for the list and after a
save, and status updates in the page target the status cell only.

## AI screening: the request to Jev is an editable template

**Context.** Testing prompts in Jev's playground, Helder found wordings that
fit his review better than Parsifal's fixed task and rules (the review context
in the state instead of in every question, no keywords, the criteria alone as
options). He wants to change the text around the data from the window, while
the data themselves — criteria, review title, objective, research questions,
PICOC, the study — keep coming from the review and the fields above.

**Decision.** Each phase has a request template (`services/screening_requests.py`),
a JSON object with `state` and `question`, shown at the end of the *Exclude/
Include with AI* window and editable as text. The data are placeholders
(`{{review}}`, `{{review.<field>}}`, `{{guidance}}`, `{{study}}`,
`{{study.<field>}}`, `{{key}}`, `{{criterion}}`) filled in by Parsifal; a whole
placeholder with an empty value is left out, as empty context fields always
were. The structure is the reviewer's too, except what Parsifal reads the
answers by: the question's `type`, and its `criteria` (exclusion: one
`{{key}}` entry, repeated per criterion, plus `none`; inclusion: `true` and
`false`). Parsifal keeps repeating the question per order and per criterion.
A template that breaks this is refused before anything is sent. The default
template reproduces the previous request exactly. A new run starts from the
template of the review's last run of the same phase, so two reviewers are
asked the same way; each run stores it in `parameters.template`. A preview
(web, `ai_screening_preview` in the API, CLI, MCP) shows the body sent about
one study without sending it, with buttons to copy `state` and `questions`
for the playground.

**Consequences.** No migration: the template lives in the run's parameters,
and runs from before it existed use the default. The setup operation returns
`template`, `template_default` and `placeholders` instead of `task`, `rules`,
`none_description` and `sent_fields`.

## Resetting the study selection

**Context.** Tuning the request to Jev means running it, reading the results,
changing the request and running again. Helder did the first reset by hand
(a backup and a script); he wants it as an action of the review, confirmed
like a deletion, that keeps the history and removes what affects the next run.

**Decision.** *Review settings → Danger zone → Reset the study selection*
(main author only; `reviews_selection_reset` in the API, `review
reset-selection` in the CLI, destructive for MCP clients). It puts every study
that is not a duplicate back to unclassified without a criterion (the actor is
their last editor), deletes the decisions of the reviewers chosen — the window
checks the AI agents and leaves people unchecked — at every stage, and
discards a run in progress. Duplicates (deduplication is not screening), the
other reviewers' decisions, the AI runs with their results and request
templates, stars, PDFs, quality assessments and extracted data are kept. The
confirmation window shows the counts and asks "I understand the
consequences", as the deletion does.

**Consequences.** No migration. The next AI run starts from the last run's
request template, which the reset keeps.

## AI screening: each question asked once; a threshold per inclusion criterion

**Context.** Testing in Jev's playground, Helder settled on a request of his
own (the review and the study's title and abstract in the state; one choice
question for exclusion and one yes/no question per inclusion criterion, with
the task, the rules and the criterion only) and asked for the system to work
the simplest way: no more asking the same question in several orders and
averaging the answers. He also found that inclusion criteria differ in how
clearly an abstract shows them, so one threshold for all of them does not fit.

**Decision.** Parsifal's default templates are his request. Each question is
asked once — `exclusion`, and `inclusion_I1`, `inclusion_I2`… — and its answer
read as it comes: exclusion rejects when `1 − p(none)` reaches the run's
threshold; inclusion accepts when every criterion's `p(meets)` reaches **that
criterion's own threshold** (`parameters.thresholds`, `{I1: 0.9, …}`). The
Include with AI window shows a threshold next to each criterion, starting from
the review's last inclusion run's (matched by criterion; 0.9 for a new one).
The API and CLI take `thresholds` (`{"I1": 0.9}` or `I1=0.9` repeated); those
left out take `threshold`, else the last run's, else 0.9. `p_include` is the
`p(meets)` of the deciding criterion, the one closest to (or furthest below)
its threshold, and the decision's comment says which one fell short.

**Consequences.** No migration. Runs made before kept `orders` and, for
inclusion, a single `threshold`, which is still honoured when one of them is
continued. Without the rotations the option order of the exclusion question is
the protocol's (alphabetical by description), and nothing compensates the
model's lean towards the first option.

## Retain with AI: one retention question per study, as in Matsui and Takaesu's study

**Context.** Helder read Matsui and Takaesu's preprint evaluating Jev for title
and abstract screening (medRxiv, 2026, doi:10.64898/2026.09.25.26364021; code at
github.com/matsuikentaro1/jev-title-abstract-screening). Their primary analysis
asked one yes/no question per record — "should it be retained for a review of
…?" — with the eligibility criteria and "retain when uncertain" rules in the
state, and retained the records with p(yes) ≥ 0.5, rejecting the rest. He asked
for that as a new button after Include with AI, leaving the two phases as they
are.

**Decision.** A third run `phase`, `retention` (*Retain with AI*). One `noul`
question, `retention`; the request template puts every inclusion and exclusion
criterion in the state through two new placeholders, `{{inclusion_criteria}}`
and `{{exclusion_criteria}}` (lists; allowed only in this phase, and at least
one of them required), and its `criteria` (true/false) are optional, as the
study sent none. The default template follows the study's wording; the
criteria come from the protocol rather than a text drafted per review.
`p(retain)` ≥ the run's `threshold` (0.01–0.99, default 0.5, the study's
prespecified cutoff) accepts the study; below it the study is rejected, without
a criterion. Default statuses A, R and U; the run changes unclassified studies
and those this reviewer accepted or rejected. `p_include` holds `p(retain)`,
`probabilities` `{"retain": p}`, and the outcomes reuse `included` and
`excluded`. Web, API, CLI and MCP take it as `phase`.

**Consequences.** One migration (the phase choice). A low threshold is allowed
because, unlike the two phases, a lower value here is the cautious one (more
studies retained); the study found 0.14–0.49 kept every study its reviewers
kept. The rejections carry no criterion, so they are not comparable criterion
by criterion with Exclude with AI's.

## AI runs: undo a run, run it again, confirm before starting

**Context.** Helder kept running AI screening runs by mistake (the wrong action,
reviewer or statuses) and then had to ask for them to be undone by hand, after a
backup, with a script that rebuilt the decisions from the earlier runs. He asked
for a control panel for the runs, in a window rather than a page: undo a run
(taking back the evaluations of it that still exist), run one again with the
same settings, and a confirmation before a run that rewrites something.

**Decision.** A window, *AI runs*, next to *Reviewer agreement*: the runs, how
much of each still stands, details (what was sent, Jev's answer per study), Run
again and Undo. Undo works only on the review's latest run, so runs are undone
one at a time from the newest (once the latest is undone, the run before it is
the latest), and only on what still stands of it: the reviewer's decision while
it is still the run's
(`StudyDecision.run`, cleared when anyone records the decision by hand), and a
study's status while nobody changed it since — same status, the run's reviewer as
last editor and the run's `processed_at` as `updated_at`, which the run now
writes. What a run replaced is kept in its result at the moment it records the
study (`status_set`, `previous_criteria`, `previous_updated_by`,
`previous_updated_at`, `previous_decision`; the status before is
`previous_status`). Undoing deletes the run and its results, as Helder chose;
a restored decision belongs again to the run that made it and a restored study
is again as that run left it, so the run before can be undone next. Undoing any
run in any order was built first — a later run whose "before" was the undone
run's "after" took over the undone run's "before" — and dropped when Helder
chose the latest run only: a stack is easier to follow, and nothing has to be
handed over between runs. Runs from before this cannot be undone
(`ScreeningRun.undoable`, false for them in the migration): they kept nothing of
what came before them. Same permissions as starting a run; never while a run is
being screened (409). Run again opens the setup window with the run's settings
(`run-id`); the API's `rerun` starts one with changes. Before starting, the
window asks `impact` and needs a second click only when the run would rewrite
decisions of the reviewer or change studies the reviewer classified; the CLI does
the same on a terminal (`--yes` skips it), through a `check` operation in the
registry that `undo` also uses to show what it will do.

**Consequences.** One migration (the new fields; existing runs not undoable). A
study edited for any reason after a run (its `updated_at` changes) keeps its
status when the run is undone, the safe side: undo never overwrites a later
change. To undo an older run, the runs after it are undone first. Undoing cannot
itself be undone, and leaves no log of the deleted run.

## Library access: open studies through CAPES without signing in for the user

**Context.** Helder reads the studies at the publishers with his institution's
access through the CAPES *Portal de Periódicos*, signed in with CAFe. Signed in,
the browser reaches a publisher at an address of the institution (EZproxy's
"HttpsHyphens" naming: `ieeexplore.ieee.org` →
`ieeexplore-ieee-org.ezNN.periodicos.capes.gov.br`), while the study window's
*External Link* goes to the publisher directly, without access. He asked whether
Parsifal could sign in to CAPES itself.

**Decision.** No sign-in in Parsifal: CAFe is a SAML federation that would have
to register Parsifal as a service, and keeping the user's institutional password
to sign in for them is unsafe and against the portal's terms (no robots). The
sign-in stays in the browser; Parsifal only writes links. Each user saves their
proxy's address (Settings → Library access, `accounts.LibraryAccess`), pasted as
any page opened through CAPES, of which only the proxy's part is kept. The study
window gets *Via CAPES* next to *External Link*: the study's DOI through the
proxy (`doi-org.ezNN…`, which Helder checked opens the publisher with access,
and asks to sign in when there is no session), else its URL through it. The DOI
comes first because it reaches the publisher's page from any source (Scopus and
Web of Science links open their record pages), and almost every study of a
review has one. Same in the API (`/integrations/library-access`, `access_url`
in every study), CLI and MCP.

**Consequences.** One table. *External Link* is unchanged. No link for a study
without a DOI whose URL's address has hyphens, since how EZproxy rewrites those
is not documented. The setting is per user: a co-author at another institution
has their own proxy, or none. Parsifal still downloads nothing from CAPES.

## AI screening without phases: Screen with AI, criteria chosen, the last run's settings

**Context.** Helder went through an external critique of how Parsifal uses Jev
(2026-10-22), point by point. One request per study stays: the article's own
data show that bundling studies costs relevant ones (0.947 → 0.920 sensitivity
from 1 to 50 studies per request), for savings of cents at his scale. He kept
Exclude and Include with AI as separate actions and asked for: a third action
that asks both in one request; no more "phase 1 / phase 2", since the actions
have no order; Retain with AI removed; default request rules that keep a study
when the abstract leaves it uncertain, changed in the template only; choosing
the criteria sent (a run of his rejected studies by a publication-period
criterion, which Jev cannot see in a title and abstract); every window starting from the last
run of the action, with a Restore defaults; whether the inclusion criteria all
must be met or one, declared in the protocol; a way to read the studies in the
order Jev ranks them; 32 requests at once. The model version stays as he
chooses it (each answer records the version that gave it).

**Decision.**
- **Screen with AI** (`phase=screen`): one request with the exclusion choice
  question and the inclusion yes/no questions; exclusion wins (a criterion
  that reaches the exclusion threshold rejects the study even when the
  inclusion criteria are met, as Helder chose), else the inclusion criteria
  accept, else the study stays unclassified. Its template has `state`,
  `exclusion` and `inclusion`.
- **Retain with AI** is gone from the actions; its runs stay in the history
  (details, undo), cannot be run again, and an unfinished one is closed.
- **Default rules**: exclusion only when clearly indicated, `none` when the
  full text is needed; inclusion yes when the study meets or may meet the
  criterion, no only when it clearly does not. Include with AI still never
  rejects, so its looser rule only accepts more for the reviewers to confirm
  at full text.
- **Criteria chosen** per run (`criteria_ids`; the run keeps
  `skipped_criteria`), with the protocol's keys (E1…/I1…) kept. A criterion
  added later starts checked.
- **Starting settings**: a new run of an action takes every setting of the
  review's last run of that action (`ai_screening.starting_settings`): the
  window shows them, and the API, CLI and MCP take them for what a start
  leaves out (`source_id` 0 for all sources). `defaults` restores Parsifal's,
  in the window with one **Restore defaults** button for everything, the
  request template included.
- **`Review.inclusion_rule`** all/any, set in Planning; Include and Screen with
  AI combine the criteria with it ("any": the criterion furthest above its
  threshold decides) and keep it in the run's parameters.
- **AI score**: the latest answer about each study gives how likely it is
  relevant (exclusion 1 − p(exclude), inclusion the deciding p(meets), screen
  the lower), shown and sortable in the study list and `ai_score` /
  `order=ai_score` in the API — the article that motivated the critique found
  Jev's probabilities rank well but are not calibrated.
- **Concurrency**: 32 requests at once and steps of 64 studies (16 reached
  about 11 studies a second against the rate limit's 18).

**Consequences.** One migration (the rule and the action's choice). The
reviewer's own request templates keep their old wording until Restore
defaults; older runs keep theirs and their rule ("all"). A start through the
API that leaves fields out now repeats the last run of the action rather than
Parsifal's defaults; scripts that relied on the defaults pass `defaults`.


## PRISMA 2020 flow diagram from the reviewers' decisions

**Context.** Helder wanted the PRISMA 2020 flow diagram (2026-10-28), with his
notes on PRISMA 2020 as the reference. Parsifal keeps one status per study, but
the stage is recorded with each reviewer's decision: he marks in the Reviewers
tab whether an accept or reject was at the title and abstract or at the full
text, and the definitive one is at the full text, with a criterion.

**Decision.**
- The boxes come from the statuses and the decisions' stage
  (`analytics.prisma`): rejected without a full-text decision = excluded at
  the screening; with one = a report assessed for eligibility; accepted with
  one = included. Accepted at the screening without a full-text decision, and
  unclassified studies, are reported as still awaiting, outside the boxes.
- Records identified per source are the studies imported from it (not the
  hits noted in the search session).
- Records excluded at the screening are split by people and automation tools
  (note b of the diagram): automation when only AI agents rejected the study
  there and no person decided it.
- "Reports not retrieved": the review marks one exclusion criterion as "full
  text not retrieved" (`Review.prisma_not_retrieved`); full-text rejections
  with it move from excluded to not retrieved. Without one the box is left
  out.
- Included = accepted at the full text. Quality is assessed on the included
  studies (PRISMA item 18), so the quality cutoff is no box of the flow.
- Boxes that do not apply are left out (previous studies, registers,
  automation before screening, other removals). Sources searched by
  snowballing, manual or other searches form the "other methods" column.
  Amended 2026-12-02: that column is screened too. A study rejected there
  without a full-text decision was excluded at the screening, so it is not
  a report sought, assessed or excluded with a reason (a reference rejected
  by its title was never sought). The template has no screening boxes in
  that column and none is drawn: its duplicates, records screened and
  records excluded (by people and automation tools, by round) are in the
  numbers and below the diagram, for the text of item 16a.
- Data Analysis only (SVG drawn in the browser, downloaded as SVG or PNG); the
  API, CLI and MCP give the numbers (`analytics_prisma`,
  `analytics_prisma_settings`). Not in the .docx.

**Consequences.** Migration `reviews.0051`. A review whose full-text decisions
were never recorded shows every accepted study as awaiting.


## Backups: the instance with its PDFs, and one review at a time

**Context.** `manage.py backup` copied the database only, so the studies'
PDFs had to be backed up apart. Helder asked (2026-10-28) for backups that
include them, and for a backup and an import in each review's settings.

**Decision.**
- **Instance** (`manage.py backup` / `restore`, `core/backups.py`): one
  `.tar.gz` with the database, every stored file (from the data directory or
  downloaded from the bucket) and a manifest with checksums; `--keep N`;
  `restore` checks the checksums and takes a backup of the current state
  first; the Docker `serve` backs up before applying migrations.
- **Review** (Review settings → Backups, main author): everything of one
  review in one `.tar.gz` (`review.json`, the PDFs, a manifest), kept on the
  server (`PARSIFAL_REVIEW_BACKUPS_KEEP`, 10), downloaded, uploaded back,
  restored over the review (its content is backed up first; it keeps its name,
  main author, people and agents with their tokens) or imported as a new
  review (New review → Import a review backup), here or in another Parsifal.
- People are matched by **username**; someone without an account gets an
  inactive one with that username, so decisions and agreement keep their
  authors. AI agents come back as agents of the review, without tokens. The
  importer is the new review's main author. Default sources are matched by
  name; ids inside the AI runs' parameters are mapped.
- A backup made by a newer Parsifal (a later `reviews` migration) is refused.

**Consequences.** Migration `reviews.0052` (`ReviewBackup`). Review backups
are stored files, so the instance backup holds them too.


## History of a review: what changed, by whom, through what

**Context.** Helder asked (2026-11-14) for a place in each review to follow its
changes, everything about the review, with filters. Only "who changed it last"
existed (`Article.updated_by`, `StudyDecision.decided_at`) plus the log of the
AI runs.

**Decision.**
- One `ReviewEvent` per change, written where the change is made: the services
  (so the web, the API, the CLI and the MCP server record alike) and the web
  views that still change models themselves. A row history per table
  (`django-simple-history` and the like) was left out: it is too technical to
  follow, and bulk `update()` calls bypass it. A bulk action is one event with
  its studies.
- An event says what was done (`summary`, without who), each field before and
  after (`changes`), the names of what it took with it (`items`), its studies
  (M2M) and the AI run. Labels are kept as they were, so an event stays
  readable when what it names is deleted; so is the actor's name.
- Who and through what come from the request (`HistoryMiddleware`; a bearer
  token is the API, with the User-Agent `parsifal-cli/…` or `parsifal-mcp/…`
  the CLI or the MCP server) or from `history.acting(...)` outside one.
- A Planning change made once the review has studies is an **amendment**
  (PRISMA 2020 item 24c), with a filter of its own.
- **History** is the review menu's last item, for every member (Review settings
  is the main author's only). Nobody edits or deletes an event.
- Review backups carry the events; importing one brings them; restoring one
  keeps the review's own History (and links it to the studies again when the
  backup was taken here).

**Consequences.** Migration `reviews.0053`. The History starts empty: what
happened before it cannot be rebuilt.


## The evidence of each value extracted

**Context.** Helder asked (2026-11-24) that each value of Data Extraction come
with its evidence: a text, written by the reviewer or the agent, saying where
the study supports it (the passage, its page, the figure or table), so that the
extraction can be checked later. Optional evidence would make little sense.

**Decision.**
- `DataExtraction.evidence` (text), one per study and field, edited under the
  value on the web and given with the value through the API, the CLI and the
  MCP server (`evidence` on `article_extraction_set`), or alone
  (`article_extraction_evidence`).
- The value is saved as soon as it changes and so is the evidence, so a value
  may stand without one for a while: it is flagged, the study's heading counts
  them, and marking the study as done is refused until each value has its
  evidence. Done is what the rest relies on (the progress of the review, the
  analysis), so evidence is required where it counts, without making the
  reviewer type both at once.
- An empty value needs no evidence; its evidence may still say, for instance,
  that the study does not report it.
- The exports put a "Field (evidence)" column after each field; the .docx
  report keeps the values only.

**Consequences.** Migration `reviews.0054`. Studies already marked as done stay
done; marking them again checks the evidence.


## Threats to validity: a list of their own, in Reporting

**Context.** Helder missed a place for the threats to validity (2026-11-24) and
asked for something generic, not a fixed structure: a threat of some type, with
a name, a description and its mitigation, after looking at how Kitchenham &
Charters (2007) and Petersen et al. (2015) treat them. Only a protocol text
(`Review.validity_threats`, API only) existed.

**Decision.**
- `ValidityThreat` (type, name, description, mitigation), one row per threat.
  The type is free text: Petersen et al. (2015) §3.6 (after Petersen & Gencel
  2013) classify threats as descriptive, theoretical, interpretive validity,
  generalizability and repeatability; many SE reviews use Wohlin et al.
  (2012)'s construct, internal, external and conclusion validity. Both are
  suggested, neither imposed. Petersen et al. (2015) §5.1.5's common threats
  are offered as examples to start from.
- The tab is the first of **Reporting**, not of Planning: threats are written
  and revised until the report (K 7 "strengths and weaknesses"), and a change
  to them made during the conduct is not an amendment to the protocol. The
  History records them under a new area, `reporting`.
- `Review.validity_threats` stays, as the protocol's planned text.
- No reordering: the list is grouped by type, in the order they were added.

**Consequences.** Migration `reviews.0055` (`ValidityThreat`, the `reporting`
area). Backups carry the threats; the report has a section for them.


## Manuscripts: named by the review, each with its versions

**Context.** Helder asked (2026-11-24) for a place to keep the texts written
from a review — a short, an extended, a standard paper, or one in a given
template — with their versions: each upload a new version, nothing
overwritten, and the PDF read, downloaded and opened on the page as a study's
full text is. The kinds must not be fixed.

**Decision.**
- `Manuscript` (any name, unique per review; a description of what sets it
  apart) with `ManuscriptVersion`s (number, file, notes). The name is the
  kind: there is no type list to outgrow; a few names are suggested.
- Every upload is the next version; a deleted version's number is never given
  again (`Manuscript.last_version`), so "v3" always means the same file.
- A version's file is a PDF, .docx, .odt, .tex or .zip, checked by its first
  bytes against its extension, up to `PARSIFAL_PDF_MAX_MB`, in the files
  storage (`reviews/<id>/manuscripts/`). PDFs are read in a viewer on the page
  (framed from this origin only); the others are downloaded, never shown, so a
  file cannot run in the site's origin.
- Manuscripts are in the History (`reporting` area) and in review backups,
  files included.

**Consequences.** Migration `reviews.0056`. The Evidence Briefing of a rapid
review is uploaded here like any other text.


## The progress of a review

**Context.** Helder asked (2026-11-24) for a progress bar of each review, on
the list of reviews and inside the review, that sums what is required without
asking for every field (one field of the PICOC is enough; a mapping study does
not need them all), grows as studies are screened, assessed and extracted, and
reaches 100% with the manuscript.

**Decision.**
- `services/progress.py` computes it on the fly: nothing is stored, so it
  cannot drift from the review.
- Phases weigh as the work they take: Planning 20%, Conducting 70%,
  Reporting 10%; inside a phase the steps share its weight equally. Planning:
  objective, PICOC (any field), research questions, search string, sources,
  selection criteria, quality checklist, extraction form (fields or facets).
  Conducting: studies imported, selection (accepted or rejected over the
  studies not duplicated), quality assessment (accepted studies with every
  question answered), data extraction (final selection marked done — done
  needs the evidence of each value). Reporting: a threat to validity, a
  manuscript with a version.
- Quality assessment is a step of SLRs; a mapping study or a rapid review
  counts it only when it has a checklist (both may leave it out).
- 100 only when every step is done; anything less shows at most 99.
- It is under the title of every page of the review (a click lists the steps,
  each linked to its page) and in the lists of reviews; `GET
  /reviews/{id}/progress` and `review progress` give the same.

**Consequences.** No migration. Each page of a review computes it (some twenty
small queries).


## Rapid reviews, phase 1: the type, the practical context, the checklist

**Context.** Plan in `doc/17-rapid-reviews.md` (Cartaxo et al. 2020), with
Helder's decisions (§6): what is specific to a rapid review exists only in
rapid reviews.

**Decision.**
- `Review.RAPID`; `is_rapid_review` switches the rest. The type labels are
  three-way; the error messages list the types from `REVIEW_TYPES`.
- The practical context is fields of `Review` (demand, its notes, practical
  problem, context, stakeholders, start date and deadline), on Protocol above
  the objectives; the selection procedure and synthesis strategy below the
  criteria. Both are saved through `update_review`, so the History records
  them as Planning (amendments once studies exist).
- The checklist reuses `ProcessChecklistItem` with `rr_*` keys
  (`services/rapid.py`); `mapping.checklist(review, catalog)` serves both
  catalogs. A concession carries its threat and a suggested type (Petersen et
  al. 2015 §3.6).
- Changed from the plan: the threats are drafted as `ValidityThreat` rows
  (Reporting → Threats to Validity, added the same day), not appended to the
  `validity_threats` text, and the Protocol shows no text panel for them. The
  draft only adds, skipping a threat with the same name. The checklist page
  saves before drafting.
- The Evidence Briefing goes to Reporting → Manuscripts.

**Consequences.** Migration `reviews.0057`. The rounds of selection (phase 2)
come next.


## Rapid reviews, phase 2: the screening rounds

**Context.** `doc/17-rapid-reviews.md` §3.5 and Helder's decisions: three
rounds in a rapid review (titles → titles and abstracts, the existing stage →
full text), no abstract-only and no partial-text round.

**Decision.**
- `StudyDecision.TITLE`; `Review.stages()` is the switch: every default stage
  is the review's first round, and a stage outside the review's rounds is
  refused (the title round in an SLR or a mapping study).
- Round mode: a study's status stays the consolidated outcome; given at a
  round, it is also the reviewer's decision there, with the same criterion,
  in the same History event (`studies.set_status(stage=…)`,
  `decisions.record_round`). Back to unclassified removes that decision; a
  duplicate is no decision.
- The queue rule of the plan, pinned by tests: first round, every study but
  the duplicates; a later round, the studies decided at it and those accepted
  and decided at the round before; pending/decided per reviewer.
- AI runs record at their round (`parameters["stage"]`; title or title and
  abstract — Jev never reads the full text); undo and the impact count use
  it. Changing the round in the window restores that round's default request
  (the title round's sends the title only).
- PRISMA: both rounds are the screening; the records excluded are split by the
  round of the latest rejection, a study rejected with no round decision
  counting at the title and abstract. The selection funnel is rapid only.
- A rapid review cannot change type while it has title-round decisions.

**Consequences.** Migration `reviews.0058` (the stage choices).


## Codes: the review numbers what it structures

**Context.** Helder typed codes into names to number them in his papers
("RQ1: …", "QL1 | …", "EX01 | …"; 34 names in his mapping study) and asked
(2026-11-26) for codes that belong to the system, following the order: moving
a research question up makes it RQ1. The criteria had no order (they were
listed by description) and a listbox for a UI.

**Decision.**
- Codes are computed from each list's order, never stored: research questions
  (sub-questions under their parent, RQ1.1), inclusion and exclusion criteria
  (a list each), quality questions, extraction fields. No leading zero
  (EC1…EC11, EX1…EX25): Helder preferred it (2026-11-26), and lists should
  not differ (IC1 next to EC01).
- `SelectionCriteria.order`, numbered by the migration in the order the
  criteria were created (his protocol's order, not the alphabetical one they
  were shown in). The criteria get the research questions' UI: a list per
  type with arrows, edit and remove.
- Prefixes per review (`Review.code_prefixes`): RQ, IC, EC, QA, EX by default,
  QP/CI/CE for a review written in Portuguese.
- The codes go wherever the items show, into the report, the exports (the
  extraction columns: "EX1 Country") and the API (`code`). The AI keeps its
  own keys (E1, I1) in what it sends and stores; it numbers in the same order,
  so EC2 is E2.
- Codes typed by hand are found by a pattern at the start of a name and
  removed when the main author ticks them (Review settings → Codes); one
  History event keeps every name as it was. References inside texts are left
  alone.

**Consequences.** Migration `reviews.0059`. The analytics' `key` of a
criterion or quality question is now its code (EC1, QA1).

## Classification facets removed: studies are classified with the extraction form

**Context.** Phase 7 added classification facets (Petersen et al. 2015 §5.1.3)
as entities of their own: a facet with categories, a classification per study,
frequencies and a facet × facet matrix. They had no web screens, so an agent
could build a form the reviewer did not see: in a rapid review (2026-11-26) an
agent split the extraction form into fields and facets, and Helder found only
the fields on the web. He noted that a facet is a choice field whose options
grow while reading, and that how a study is classified and how the result is
analysed is the reviewer's interpretation, not something Parsifal should
shape.

**Decision.**
- The facets go: model, service, API, CLI and MCP operations, report sections
  and the facet analytics. A study is classified with a single or multiple
  choice field of the data extraction form; its value needs evidence like any
  other.
- No conversion of the existing facets: the agent driving the review creates
  the fields it needs (Helder's choice). Migration `reviews.0060` drops the
  tables.
- The usual schemes (research type, contribution type, research method, venue
  type, study focus) stay in the in-app docs as suggestions, not templates.
- Old backups that hold facets still import; the facets are left out.

**Consequences.** Every feature is again in all four interfaces. *Data
Analysis* counts the studies per option; a cross of two fields is drawn from
the extraction export with the reviewer's own tools.

## Snowballing: collections from exported BibTeX files

**Context.** A rapid review needed snowballing (2026-12-01). A source could be
documented as searched by snowballing and take an import, but not where each
candidate came from (seed, direction, iteration), and the PRISMA diagram
counted every rejection there as a report assessed. Helder wants the studies of
a review to keep coming only from files exported from databases, never typed,
and chose a lean version over a full plan.

**Decision.**
- A collection (`SnowballCollection`) is one BibTeX file: the references
  (backward) or the citations (forward) of one seed, with the tool it was
  exported from, the date (PRISMA 2020 item 6), the entries read and the
  entries the review had already. No content: the tool listed none.
- A seed is an included study, accepted with a decision at the full text
  (Wohlin 2014 §3.2: only a study finally included goes into the snowballing).
  The iteration is the seed's plus one; the search's studies are 0. The
  overview groups the seeds by iteration; one that includes none ends it.
- An entry the review has already, whatever its status, is only counted: it
  was examined (Wohlin 2014 §3.2.1). Same DOI, or same title unless both DOIs
  differ, as `duplicate_report` groups. The others become unclassified studies
  of the review's snowballing source (created as "Snowballing" when it has
  none), each pointing to its collection, and are screened as usual: rounds,
  decisions, AI screening by source.
- Year, language and publication type are ordinary exclusion criteria at the
  first round, not a filter of their own.
- PRISMA: the records identified by citation searching are the entries;
  `already_in_review` is given apart.
- A collection goes with its studies only while none was screened.
- Left for later: fetching references and citations from an API (OpenAlex,
  Crossref, Semantic Scholar), wild cards and borderline articles (Wohlin et
  al. 2022 §4.2.1), every seed that found the same study (§5.3: only the first
  collection keeps it; later ones count it as already in the review), the
  citation context, the citation matrix and timeline (Wohlin 2014 §4.8), the
  trail export and an iteration limit.

**Consequences.** Migration `reviews.0061` (additions only). Review backups
carry the collections. Studies imported before, and plain imports into a
snowballing source, keep working without a collection.

**Amended 2026-12-02: snowballing is a choice of the protocol.** Helder asked
for it to be optional and decided in Planning. Planning → Snowballing turns it
on or off and sets its directions (both, backward only, forward only) and
how many iterations (none: until an iteration includes no new study, Wohlin
2014 Figure 1). Conducting shows the Snowballing tab, and the progress bar its
step, only when it is on; collections outside the protocol's directions or
iterations are refused. A change the collections contradict (off, a
direction or an iteration they have) is refused: they are deleted first. The
protocol report gives it under the sources. Migration `reviews.0062` turns it
on for the reviews that already have collections.

## API keys and agents belong to people, not to reviews

**Date:** 2026-12-15 · **Status:** accepted (supersedes "Agents are co-authors
created from the review")

**Context.** One agent per review meant creating the same Claude or Codex
agent again in every review, and an agent could not create a review. Helder
uses one agent per AI (a key for Claude Code, another for Codex) across all
his reviews, and wants its key to do everything he does there.

**Decision.** *Settings → API keys* is the one place for keys and agents. A
key is created for **a new agent** (an account of its own, `agent-<name>`, no
password: `accounts.Agent`, owned by the person), for **one more key of an
agent**, or for **myself** (it acts as the person). An agent works on every
review of its owner with the owner's permissions, main author included: it
creates (the owner is the main author; the history names the agent), changes,
renames and deletes reviews and uses the owner's library
(`accounts.models.principal`, `Review.is_owned_by`). What it records is its
own, so it is one more reviewer (`Review.members`: author, co-authors and the
owner's active agents). Keys and agents are managed **only in the browser**:
the API, CLI and MCP list them (`tokens_list`, `agents_list`) but cannot
create, revoke or delete them, so a leaked key cannot make more keys.
Deactivating an agent revokes its keys and locks the account, keeping what it
recorded; deleting it deletes the account and everything under it in every
review, with what it recorded per review shown first. *Manage access* only
lists who works on the review. Several people on one review stays a question
for later.

**Consequences.** Migrations `accounts.0005` (`Agent`) and `reviews.0063`
(each review agent becomes an agent of the review's main author and stops
being a co-author; `ReviewAgent` deleted). Removed: `agents_create`,
`agents_new_token`, `agents_delete`, `tokens_create`, `tokens_revoke`,
`tokens_delete` and their CLI commands. `GET /me` gives `agent_name` and
`acts_for`. Review backups carry the agents among their users; an import
matches them by username among the importer's agents, else creates one
without keys.
