# 14 — JSON API v1

Implemented in phase 3 with [django-ninja](https://django-ninja.dev/) on top of
the service layer ([11-system-design.md](11-system-design.md) §3). Everything
a member can do in the web UI for a review is available here; the CLI and the
MCP server (phases 4–5) are thin clients of this API.

- Base URL: `/api/v1/`
- Interactive docs (Swagger UI): `/api/v1/docs` · OpenAPI document: `/api/v1/openapi.json`
- Code: `parsifal/api/` (`api.py`, `auth.py`, `errors.py`, `deps.py`,
  `v1/routers/*.py`, `v1/schemas/*.py`), tests in `parsifal/api/tests/`.

## Authentication

| Method | How | Notes |
|--------|-----|-------|
| API key | `Authorization: Bearer pfl_…` | Created only in the browser, **Settings → API keys** (`/settings/tokens/`), or by an administrator with `manage.py create_api_token --user <name>`. A key acts as its person ("myself") or belongs to an **agent** of that person. Stored hashed; shown once; revoked and deleted on the same page. The API cannot create, revoke or delete keys or agents. |
| Browser session | Django session cookie (+ CSRF token for unsafe methods) | Lets the web UI call the API. |

Requests act **as the key's account**. An agent's account works on every
review of its owner with the owner's permissions (main author included: it
can create, rename and delete reviews); what it records is its own. A review
an agent creates has the owner as main author. Otherwise the author/co-author
rules of each review apply. Non-members get `404` for a review (existence is not
leaked); owner-only operations return `403` for co-authors. Administrators
(`is_superuser`) additionally list every review and manage users.

## Conventions

- JSON in and out, snake_case, integer ids, ISO-8601 timestamps.
- `GET` collections of articles and reviews are paginated: `?limit=&offset=` →
  `{"count": n, "items": [...]}` (default 100, max 1000). Other collections
  are small and returned as plain arrays.
- `PATCH` = partial update (only the fields sent); `PUT` = replace one value.
- Successful `DELETE` → `204`. Creation → `201`.
- Errors: `{"detail": "...", "code": "...", "field": "..."}` with
  `404 not_found` (also for a child id that belongs to another review),
  `403 permission_denied`, `409 conflict`, `422 validation_error` (domain
  rules) — request-shape errors from the schema layer return Ninja's standard
  `422 {"detail": [...]}`.
- Every operation has a stable `operationId` (e.g. `articles_set_status`);
  the CLI commands and MCP tools are named after them.

## Resources

Paths below are relative to `/api/v1`. `{rid}` = review id.

### Account

| Method & path | operationId | Purpose |
|---------------|-------------|---------|
| `GET /me` · `PATCH /me {first_name?, last_name?, email?, study_columns?, theme?}` | `me` · `me_update` | Current user, number of active keys, `agent_name` and `acts_for` (for an agent's key: its name and the username of its owner), `study_columns` (the columns of the study list on Study Selection, in order — the web's Columns window) and `theme` (system — as the device is set —, light or dark; Settings → Profile); change your own profile fields |
| `GET /tokens` | `tokens_list` | The keys of the account in use (never the key itself) |
| `GET /agents` | `agents_list` | The agents of the person you act for: `name`, `username`, `user_id`, `is_active`, `active_keys` and what each recorded (`decisions`, `quality_assessments`, `data_extractions`) |
| `GET /users` · `POST /users {username,email,password?,first_name?,last_name?}` | `users_*` | Administrators only |
| `GET /sources/defaults` | `sources_defaults` | The default digital libraries |

### Reviews and membership

| Method & path | operationId |
|---------------|-------------|
| `GET /reviews?author=&name=&q=&limit=&offset=` | `reviews_list` |
| `POST /reviews {title, description?}` | `reviews_create` |
| `GET /reviews/{rid}` · `PATCH /reviews/{rid}` (title, description, objective, population, intervention, comparison, outcome, context, quality_assessment_cutoff_score; `snowballing`, `snowballing_directions` both/backward/forward, `snowballing_iterations` from 1, 0 or null: no limit — refused when the collections would disagree) · `DELETE` (owner) | `reviews_get` · `reviews_update` · `reviews_delete` |
| `GET /reviews/{rid}/overview` | `reviews_overview` — counts per section and per article status; the first call an agent should make |
| `GET /reviews/{rid}/progress` | `reviews_progress` — how far the review has come (`services/progress.py`), as its progress bar shows it: `percent` (0–100; 100 only when every step is done), `phases` (`key`, `label`, `weight` — planning 20, conducting 70, reporting 10 —, `percent`, `steps` with `key`, `label`, `done` 0–1, `detail`) and `next` (the first step not done). A protocol step is done with at least one item; studies count in proportion; quality assessment is a step of SLRs, and of other reviews with a checklist |
| `PUT /reviews/{rid}/name {name}` (owner) | `reviews_rename` |
| `GET /reviews/{rid}/backups` · `POST /reviews/{rid}/backups` · `POST /backups/upload` (multipart `file`) · `GET /backups/{id}/download` · `POST /backups/{id}/restore` · `DELETE /backups/{id}` (owner) | `reviews_backups_list` · `_create` · `_upload` · `_download` · `_restore` · `_delete` — backups of one review kept on the server (`PARSIFAL_REVIEW_BACKUPS_KEEP`, 10): everything of it (protocol, sources, studies and PDFs, decisions, AI runs, quality, extraction, classification) in one `.tar.gz` (`review.json`, `files/`, `manifest.json` with checksums); restore replaces the review's content, keeping its name, main author, people and agents (with their tokens), after backing up what it has |
| `POST /reviews/import` (multipart `file`) | `reviews_import` (201) — a new review from a review backup, the caller its main author; people matched by username (missing ones get an inactive account), AI agents recreated without tokens, default sources matched by name |
| `POST /reviews/{rid}/selection/reset {reviewer_ids?}` (owner) | `reviews_selection_reset` — back to the start of study selection: every study but duplicates becomes unclassified without a criterion, the decisions of `reviewer_ids` are deleted (every stage), a run in progress is discarded; the AI run log, stars, PDFs, quality and extraction data are kept; returns `{unclassified, decisions_deleted, runs_discarded}` |
| `GET /reviews/{rid}/members` | `members_list` — who may record decisions: the main author, co-authors and the main author's active agents |
| `GET /reviews/{rid}/history?area=&action=&actor=&via=&article_id=&since=&until=&q=&amendments=` | `history_list` (paginated) — every change to the review, newest first: `created_at`, `actor` (username), `actor_name`, `via` (web, api, cli, mcp, system), `area`, `action` (add, change, remove), `summary`, `subject`/`subject_id`, `changes` (`key`, `field`, `before`, `after`), `items`, `article_ids`, `run_id`, `amendment` (a Planning change once studies were imported; PRISMA 2020 item 24c) |

An **agent** is an AI (Claude Code, Codex, …) with an account of its own (`agent-<name>`, no password) that belongs to a person and works on all that person's reviews in the person's name; its decisions are those of one more reviewer. Agents are created, given keys, deactivated (keys revoked, records kept) and deleted (permanent: the account, its keys and everything recorded under it in every review) only in **Settings → API keys**.

### Protocol (planning)

| Method & path | operationId |
|---------------|-------------|
| `GET/POST /reviews/{rid}/questions` · `PATCH/DELETE /questions/{id}` · `PUT /questions/order {ids}` | `questions_*` |
| `GET/POST /reviews/{rid}/keywords` (`description`, `related_to` P/I/C/O, `synonyms[]`) · `PATCH/DELETE /keywords/{id}` · `POST /keywords/import-picoc` | `keywords_*` |
| `GET/PUT /reviews/{rid}/search-string` · `POST /search-string/generate` | `search_string_*` |
| `GET/POST /reviews/{rid}/sources` (`{source_id}` default library or `{name,url}` custom) · `PATCH/DELETE /sources/{id}` | `review_sources_*` |
| `GET /reviews/{rid}/sources/search-strings` · `PUT/DELETE /sources/{id}/search-string` · `POST /sources/{id}/search-string/copy-generic` | `source_search_string*` |
| `GET /reviews/{rid}/sources/imports` | `source_imports_list` — the Import Studies table: each source, its imported studies and its date of search (`searched_at`) |
| `GET/POST /reviews/{rid}/criteria` (`criteria_type` I/E) · `PATCH/DELETE /criteria/{id}` · `PUT /criteria/order {ids}` (one type) | `criteria_*` · `criteria_reorder` |
| `GET /reviews/{rid}/codes` · `POST /codes/strip {keys?}` | `reviews_codes` (the prefixes and `written`: the names starting with a code typed by hand, `key`, `kind`, `code`, `written`, `before`, `after`) · `reviews_codes_strip` (removes them; one History event, review area). Every question, criterion, quality question and extraction field carries its `code` (RQ1, RQ1.1, IC1, EC1, QA1, EX1: from its order, no leading zero, `services/codes.py`); `PATCH /reviews/{rid}` takes `code_prefixes` (`{"question": "QP"}` or `["question=QP"]`; a kind left out keeps its prefix) |

### Quality assessment

| Method & path | operationId |
|---------------|-------------|
| `GET/POST /reviews/{rid}/quality/questions` · `PATCH/DELETE /{id}` · `PUT /order` | `quality_questions_*` |
| `GET/POST /reviews/{rid}/quality/answers` (`description`, `weight`) · `POST /answers/suggested` · `PATCH/DELETE /{id}` | `quality_answers_*` |
| `GET /reviews/{rid}/quality/max-score` · `PUT /quality/cutoff {cutoff}` · `GET /quality/summary` | `quality_max_score` · `quality_set_cutoff` · `quality_summary` |
| `GET /reviews/{rid}/articles/{aid}/quality` · `PUT {question_id, answer_id}` (no `answer_id`: clear the answer) | `article_quality_get` · `article_quality_assess` (records the acting user) |
| `GET /reviews/{rid}/quality/studies?q=&state=done|pending|above|below&order=title|-title|year|-year&limit=&offset=` | `quality_studies` — the accepted studies as Quality Assessment lists them, each with `score` and `answered` (questions with an answer); `q` searches the title; `above`/`below`: score above the cutoff, or at most it |

### Manuscripts

| Endpoint | operationId |
|---|---|
| `GET/POST /reviews/{rid}/manuscripts` (`name`, `description`) · `PATCH/DELETE /{id}` | `manuscripts_list` (each with its `versions`, the newest first: `number`, `filename`, `content_type`, `size`, `sha256`, `notes`, `created_by`, `created_at`) · `manuscripts_create` · `manuscripts_update` · `manuscripts_delete` (with every version) |
| `POST /reviews/{rid}/manuscripts/{mid}/versions` (multipart `file`, `notes`) · `GET /versions/{vid}/file` · `DELETE /versions/{vid}` | `manuscripts_versions_upload` (201; the next number; PDF, .docx, .odt, .tex or .zip matching its extension, up to `PARSIFAL_PDF_MAX_MB`) · `manuscripts_versions_download` · `manuscripts_versions_delete` |

### Threats to validity

| Endpoint | operationId |
|---|---|
| Rounds (rapid reviews) | `articles_list` takes `stage` and `stage_state` (pending / decided by the caller) — a round's queue; `articles_set_status` takes `stage` (also the caller's decision at that round; `match_stage`, `match_stage_state` with `all_matching`); the decisions take `stage` `title` and default to the review's first round; `ai_screening_start` / `_preview` / `_impact` / `_rerun` take `stage` (title or title_abstract; the title round's default request sends the title only) and `pending`, and the setup gives `stages` and `start.stage` / `start.pending` |
| `POST /reviews/{rid}/threats/draft` | `threats_draft` — rapid reviews (422 otherwise): a threat per concession of the rapid review checklist applied (its type, the threat, its justification as the mitigation), appended; returns those added |
| `GET /threats/types` | `threat_types` — the types suggested (Petersen et al. 2015 §3.6; Wohlin et al. 2012) and examples of threats (Petersen et al. 2015 §5.1.5); any other type is accepted |
| `GET/POST /reviews/{rid}/threats` (`title`, `category`, `description`, `mitigation`) · `PATCH/DELETE /{id}` | `threats_list` · `threats_create` · `threats_update` · `threats_delete` — in the History under `reporting` |

### Data extraction

| Method & path | operationId |
|---------------|-------------|
| `GET/POST /reviews/{rid}/extraction/fields` (`field_type` B/S/F/I/D/O/M, `lookup_values[]`) · `PATCH/DELETE /{id}` · `PUT /order` | `extraction_fields_*` |
| `GET /reviews/{rid}/articles/{aid}/extraction` · `PUT {field_id, value | values[], evidence?}` · `PUT /extraction/evidence {field_id, evidence}` · `PUT /extraction/done {done}` | `article_extraction_get` · `_set` · `_evidence` · `_done` — each value comes with its `evidence` (where the study supports it: the passage, its page, the figure or table) and `needs_evidence` (a value without one); `evidence` left out keeps it; marking a study as done is refused (422) while a value has no evidence |
| `POST /reviews/{rid}/extraction/clear {article_ids | all_studies, field_ids?, evidence_only?}` | `extraction_clear` (destructive) — deletes extracted values with their evidence, or only the evidence (`evidence_only`), keeping the form and the ids of its fields: of the studies `article_ids` or, said explicitly, of every one (`all_studies`; neither or both: 422); of every field, or only of `field_ids` (an empty list is refused, 422). A study that loses a value or an evidence goes back to not done. Returns `{values, evidence, studies, undone, message}` |
| `GET /reviews/{rid}/extraction/studies?q=&done=&limit=&offset=` | `extraction_studies` — the final-selection studies as Data Extraction lists them (by title), each with its quality `score`, `finished_data_extraction`, `filled` (fields with a value) and `without_evidence` (of those, the ones with no evidence); `q` searches the title |

Values: booleans `"True"/"False"`, floats accept `,`, dates `MM/DD/YYYY`
(returned as `YYYY-MM-DD`), select-one takes a lookup id in `value`,
select-many takes the full list of lookup ids in `values` (set semantics).

### Articles (studies)

| Method & path | operationId |
|---------------|-------------|
| `GET /reviews/{rid}/articles?source_id=&status=U|A|R|D&q=&finished_data_extraction=&starred=&order=&limit=&offset=` | `articles_list` — `order` is a column of the study list (`title`, the default, `ai_score`, `star`, `bibtex_key`, `author`, `journal`, `year`, `source`, `doi`, `document_type`, `language`, `publisher`, `criteria`, `created_by`, `created_at`, `updated_by`, `updated_at`, `status`; `-` before it reverses it; studies without the value last, ties by title); `order=ai_score`: the most likely relevant first by the latest AI run (every study carries `ai_score`, 0–1: exclusion 1 − p(exclude), inclusion the deciding p(meets), screen the lower; null when no run answered about it); `q` searches the title, DOI (also pasted as a doi.org link), BibTeX key, authors, keywords and abstract; `starred=true` keeps the starred ones. The study list's filters combine (each narrows; values of one widen; `services.study_filters`): `status` several (`U,R`), `criteria` (ids, `I`, `E`, `none`), `full_text`/`abstract`/`doi`/`comments` (`yes`/`no`), `year_from`/`year_to`, `document_type`/`language` (`|`-separated; `none`), `journal` (contains), `origin` (`search`/`snowballing`), `ai` (`screened`/`unscreened`), `ai_min`/`ai_max` (%), `decided_by`/`pending_for`/`included_by`/`excluded_by` (user ids), `conflict=yes`; a wrong value → 422 |
| `POST /reviews/{rid}/articles {source_id, …fields}` | `articles_create` |
| `GET/PATCH/DELETE /reviews/{rid}/articles/{aid}` | `articles_get` · `articles_update` · `articles_delete` |
| `POST /reviews/{rid}/articles/status {ids[] \| all_matching + match_source_id?, match_status?, match_q?, match_starred?, match_filters? (the other filters as a query string, `status=U&full_text=no`); status, selection_criteria_id?, comments?}` | `articles_set_status` — on `ids`, or with `all_matching` on every study that matches the study list's filters (every study when none is given); both or neither → 422 |
| `POST /reviews/{rid}/articles/import {source_id, bibtex, searched_at?}` · `POST /articles/import/file` (multipart `source_id`, `file`, `searched_at?`) | `articles_import` · `articles_import_file` → `{imported, failed, warnings[], article_ids[]}`; `searched_at` (YYYY-MM-DD) is saved as the source's date of search first |
| `GET /reviews/{rid}/articles/duplicates` · `POST /duplicates/resolve {ids?}` | `articles_duplicates` · `articles_resolve_duplicates` |
| `POST /reviews/{rid}/articles/delete {ids[] \| all_matching + match_*}` · `POST /articles/clear {source_id, status?}` | `articles_delete_batch` · `articles_clear` (bulk delete; `clear` empties one source, e.g. after importing the wrong export) |
| `PUT /reviews/{rid}/articles/{aid}/star` · `DELETE …/star` | `articles_star` · `articles_unstar` → the article. One star per study in the review, shared by every member (`starred`, `starred_by`, `starred_at` on every article); starring again keeps who starred it first; the status is untouched. One study at a time: there is no bulk star |
| `POST /reviews/{rid}/articles/{aid}/pdf` (multipart `file`) · `GET …/pdf` · `DELETE …/pdf` | `articles_pdf_upload` → `201 {filename, content_type, size, sha256, uploaded_by, uploaded_at}` · `articles_pdf_download` (the file, `Content-Disposition: attachment` with the uploaded name; streamed from the bucket too) · `articles_pdf_delete` → 204 |

The study's full text: one PDF per study, any status, up to `PARSIFAL_PDF_MAX_MB` (50 MB by default); anything
else is a 422 on `file`. Uploading again replaces it; the status and `updated_by` are untouched. Every article
carries `pdf` (that object, or `null`); 404 when downloading or deleting a PDF that does not exist.

### Snowballing

Only when the protocol has it (`snowballing` on the review; Planning → Snowballing), in its directions and up to its
iterations (422 otherwise). A seed is an included study (accepted with a decision at the full text). A collection is one BibTeX file of its
references (`backward`) or of the studies citing it (`forward`), exported from a database; entries the review has
already (any status; same DOI, or same title unless both DOIs differ) are only counted, the others become unclassified
studies of the snowballing source — created as "Snowballing" when the review has no source searched by snowballing —,
each with its `snowball_collection_id`, screened like any other. The iteration is the seed's plus one (the search's
studies are 0).

| Method & path | operationId |
|---------------|-------------|
| `GET /reviews/{rid}/snowballing/seeds` | `snowballing_seeds` → `{enabled, directions, max_iterations, source_id, iterations: [{iteration, seeds: [{article_id, title, year, included, collections[]}], collections, studies, included, rejected, pending, ended}]}` — the seeds of iteration n are the studies included in n − 1; a seed no longer included still shows when it has collections; `ended`: every seed collected in the protocol's directions, nothing left to decide, and none included or the protocol's last iteration |
| `GET /reviews/{rid}/snowballing/collections?seed_id=&direction=&iteration=` | `snowballing_collections_list` → `[{id, seed_id, seed_title, direction, iteration, tool, collected_at, entries, already_in_review, studies, created_by, created_at}]` |
| `POST /reviews/{rid}/snowballing/collections {seed_id, direction, tool, bibtex?, collected_at?, source_id?}` · `POST /collections/file` (multipart, `file`) | `snowballing_collections_import` · `snowballing_collections_import_file` → `201 {collection, imported, failed, warnings[], article_ids[]}`; no `bibtex`: the tool listed none; `collected_at` is today when left out; `source_id` when the review has several snowballing sources; 422 when the seed is not included |
| `DELETE /reviews/{rid}/snowballing/collections/{cid}` | `snowballing_collections_delete` — with the studies it brought in, only while none was screened (409 otherwise) |

In `analytics_prisma`, the records identified by citation searching are the collections' entries;
`other_methods.already_in_review` counts the entries not screened again.

### Search documentation, test set, checklist (optional for any review; phase 7)

| Method & path | operationId |
|---------------|-------------|
| `GET/POST /reviews/{rid}/test-set` · `PATCH/DELETE /test-set/{id}` · `POST /test-set/match` | `test_set_*` — known papers, matched by DOI or normalised title after every change to the studies (`match` forces it); `recall` = found/total |
| `GET /reviews/{rid}/checklist?catalog=petersen|rapid` · `PUT /checklist/{key} {applied, notes}` | `checklist_*` — Petersen et al. (2015) Table 8 actions (`petersen`, the default), or the rapid review checklist (`rapid`, rapid reviews only, 422 otherwise: the collaboration with practitioners and the concessions, `rr_*` keys, each with its `threat`; `notes` is the justification; a change is a Planning event, an amendment once studies exist) |
| `PATCH /reviews/{rid}/sources/{sid}/search {search_type, searched_at, years_from, years_to, result_count}` | `source_search_update` — search documentation (K 6.1.4); only the fields sent change, null (or `""` for the date) clears one |

`ReviewOut`/`PATCH` also carry `review_type` (`slr`, `mapping` or `rapid`),
`selection_procedure`, `synthesis_strategy`, `validity_threats` and, for rapid
reviews, the practical context: `demand` (practitioners, agenda, prospected,
organisation, other), `demand_notes`, `practical_problem`, `practical_context`,
`stakeholder_roles`, `started_on`, `deadline` (YYYY-MM-DD; `""` clears; the
deadline cannot come before the start); `ArticleOut` carries `found_via_id`.
The DOCX report accepts the extra sections `selection_procedure`,
`synthesis_strategy`, `validity_threats`, `test_set`, `search_documentation`,
`process_checklist`,
`threats`, and for rapid reviews `practical_context` and `rapid_checklist`; its
`quality_assessment` / `data_extraction` / `data_analysis` sections now have
content.

### Multi-reviewer decisions (phase 8)

| Method & path | operationId |
|---------------|-------------|
| `GET /reviews/{rid}/decisions?stage=&user_id=&article_id=&status=` · `POST {ids[], status, stage?, selection_criteria_id?, comments?}` | `decisions_list` · `decisions_record` — records **the caller's** decision; `Article.status` is untouched |
| `GET /reviews/{rid}/articles/{aid}/decisions` · `DELETE /articles/{aid}/decisions/mine?stage=` | `article_decisions` · `decisions_remove_mine` |
| `GET /reviews/{rid}/decisions/summary` | `decisions_summary` |
| `GET /reviews/{rid}/decisions/agreement?stage=&user_a_id=&user_b_id=` | `decisions_agreement` — Cohen's kappa, percent agreement, Landis & Koch label |
| `GET /reviews/{rid}/decisions/disagreements?stage=&user_a_id=&user_b_id=` | `decisions_disagreements` — between the two reviewers given (different ones), else among all; still listed after a consolidation (decisions are kept); `article.status` / `article.updated_by` show whether it was settled |
| `POST /reviews/{rid}/decisions/consolidate {stage, rule: unanimous | any_include | majority, ids?, user_ids?}` | `decisions_consolidate` — only the decisions of `user_ids` (at least two) when given; sets `Article.status` (and `updated_by`) where the rule decides → `{resolved, unresolved, changed, resolved_ids, unresolved_ids, changed_ids}`; `changed` are those whose status was different |

Recommended flow for an agent: `decisions_record` its screening decisions
with the criterion as reason; the human reviewer records theirs; both check
`decisions_agreement` / `decisions_disagreements`; the human runs
`decisions_consolidate` (or `articles_set_status` for individual overrides).

### Exclude and include with AI (Jev) — phases 1 and 2 of study selection

| Method & path | operationId |
|---------------|-------------|
| `GET /integrations/library-access` · `PUT {address}` · `DELETE` | `library_access_get` · `library_access_set` · `library_access_delete` — your library proxy (Settings → Library access), e.g. your institution's CAPES access: `{configured, proxy, label, updated_at}`. `address` is the proxy's or that of any page opened through it; only the proxy's address is kept (422 when it is not a web address, or is the CAPES portal itself). Every `ArticleOut` then carries `access_url` (the DOI, else the URL, through the proxy; null without one), and every `SourceOut` the source's address through it |
| `GET /integrations/jev` · `PUT {api_key?, model?}` · `POST /integrations/jev/test {api_key?}` · `DELETE` | `jev_integration_get` · `jev_integration_set` · `jev_integration_test` · `jev_integration_delete` — the caller's own key (Settings → Integrations); never returned, only `masked_key`. A blank value keeps the saved one. `test` lists Jev's models for the saved key, or for `api_key` without saving it (what Settings uses while you type), and answers 422 if Jev rejects the key, 502 if Jev fails |
| `GET /reviews/{rid}/ai-screening?phase=exclusion|inclusion|screen&defaults=` | `ai_screening_setup` — `start`: every setting a run of the action starts from (`from_run_id`, `reviewer_id`, `model`, `context`, `guidance`, `template`, `threshold`, `thresholds`, `source_id`, `statuses`, `criteria_ids`): the review's last run of that action's, or Parsifal's defaults with `defaults=true` (or when there is no run yet); the review's criteria of the action (exclusion: `E1…` + `none`; inclusion: `I1…`, one yes/no question each; screen: both; `question_type` `choice`, `noul` or `choice+noul`), `inclusion_rule` (all/any), `template_default`, `placeholders`, threshold range (0.9, 0.5, 0.99; `inclusion_threshold_min` 0.01), `configured`, `key_owner`, `model` and Jev's `models`: those of the main author's key, which the review's runs use whoever starts them, who you may screen as, the unfinished run, studies per scope and status, step sizes |
| `POST /reviews/{rid}/ai-screening/runs {reviewer_id, phase?, model?, title?, objective?, research_questions?, population?, intervention?, comparison?, outcome?, context?, guidance?, template?, threshold?, thresholds?, source_id?, statuses?, criteria_ids?, defaults?}` | `ai_screening_start` (201) — decisions recorded as `reviewer_id` (any member of the review, whoever calls it; the run keeps `started_by`). Whatever is left out takes the setup's `start` (the last run of the action), or Parsifal's defaults with `defaults`; `source_id` 0 means all sources. `criteria_ids`: the criteria sent (`skipped_criteria` in the parameters). `threshold` 0.5–0.99 to reject (exclusion and screen); `thresholds` per inclusion criterion, 0.01–0.99 (`{"I1": 0.9}` or `["I1=0.9"]`; inclusion and screen), combined by the protocol's `inclusion_rule` (kept in the parameters). Screen: rejected when the exclusion threshold is reached, else accepted when the inclusion criteria are met, else unclassified. `phase=retention` is refused (422: Retain with AI was removed) |
| `POST /reviews/{rid}/ai-screening/preview {phase?, model?, <context fields>?, guidance?, template?, source_id?, statuses?, criteria_ids?, defaults?, article_id?}` | `ai_screening_preview` — the body a run with these settings would send to Jev (`model`, `state`, `questions`) about `article_id` or the first study in scope with a title or abstract; what is left out as in the start operation; nothing is sent |
| `POST /reviews/{rid}/ai-screening/runs/{id}/step {size?}` | `ai_screening_step` — screens the next 1–64 studies (default 64), up to 32 at a time and spaced under Jev's rate limit (`JEV_REQUESTS_PER_MINUTE`), with the caller's key; returns `{run, results[]}` |
| `GET /reviews/{rid}/ai-screening/runs` · `GET /runs/{id}` · `GET /runs/{id}/results?outcome=` (paginated) | `ai_screening_runs_list` · `ai_screening_runs_get` (with the parameters snapshot) · `ai_screening_results` (`status`: the status the run gave the study, R, A or U, and `kept_status` when the study kept another; probabilities, `p_exclude`, `p_include`, criterion, errors; `outcome` excluded, passed, included, undecided, error, pending). Every run carries `standing` (its decisions that are still the reviewer's; null for runs made before Parsifal kept what came before a run), `undoable` and `undo_blocked` (why you cannot undo it now) |
| `POST /reviews/{rid}/ai-screening/impact {phase?, reviewer_id?, statuses?, source_id?, run_id?, defaults?}` | `ai_screening_impact` — what a run would rewrite before starting it: `studies` it sends, `decisions` of the reviewer it replaces, `classified` (studies the reviewer classified with a status the run may change), `confirm` (either is not zero), `message`; what is left out takes the last run's settings, or with `run_id` that run's. The CLI asks it before `start`, `run` and `rerun` on a terminal |
| `POST /reviews/{rid}/ai-screening/runs/{id}/rerun {reviewer_id?, model?, threshold?, thresholds?, statuses?, source_id?, criteria_ids?}` | `ai_screening_rerun` (201) — a new run with the settings of run `id` (action, reviewer, model, context, guidance, template, thresholds, criteria, source, statuses), changing those given; the criteria are the review's current ones (those the run left out stay out; an inclusion criterion keeps its threshold, matched by id; in inclusion `threshold` alone replaces them all). Retention runs cannot be run again. Step it as any run |
| `GET /reviews/{rid}/ai-screening/runs/{id}/undo` · `POST …/undo` | `ai_screening_undo_preview` · `ai_screening_undo` (destructive) — `{screened, statuses_restored, back_to {status: n}, statuses_kept, decisions_restored, decisions_removed, decisions_kept, message}`. Undo takes back what still stands of the run — studies whose status it changed and nobody changed since go back to their status, criterion and last editor from before; the reviewer's decisions still the run's go back to the ones it replaced, or are removed — then deletes the run. Only the review's latest run can be undone; the run before it becomes the latest; any member may undo it, whoever it was made as. 409 while a run is being screened, 422 for a run that is not the latest and for runs made before Parsifal kept what came before a run |

A run does nothing until `step` is called; call it until `run.status` is no
longer `running`. A run cannot be cancelled: if Jev refuses the key or is
unavailable, the step returns with `run.error` set and the remaining studies
kept, and stepping it again later continues it (with the parameters it started
with); starting a new run discards an unfinished one (the web page does the same in the browser; the CLI command
`ai-screening run` and the MCP tool `parsifal_ai_screening_run` loop for
you). A run sends the studies with the chosen statuses and records the
reviewer's decision for each: rejected with a criterion when
`p_exclude = 1 − p(none) ≥ threshold`, otherwise unclassified. The study's
status follows only when it was unclassified (rejected, or stays unclassified)
or rejected by this same reviewer (new criterion, or back to unclassified);
accepted studies, duplicates and studies rejected by someone else keep theirs,
so two reviewers can screen the same studies and be compared.

What is sent about each study is the run's request template
(`services/screening_requests.py`): a JSON object with `state` (what Jev reads)
and `question` (what it is asked), where `{{review}}`, `{{review.title}}`…,
`{{guidance}}`, `{{study}}`, `{{study.title}}`, `{{study.keywords}}`,
`{{study.abstract}}`, `{{key}}` and `{{criterion}}` are filled in by Parsifal and
everything else is the reviewer's to word. The question keeps its `type`, and
its `criteria` keep the keys Parsifal reads the answers by (exclusion: one
`{{key}}` entry, repeated per criterion, and `none`; inclusion: `true` and
`false`). Each question is asked once (exclusion: `exclusion`; inclusion:
`inclusion_I1`…) and its answer read directly. Runs store it in
`parameters.template`.

An inclusion run asks one yes/no question (Jev's `noul`) per inclusion
criterion and keeps the probability of yes, `p(meets)`, per criterion in
`probabilities`. Each criterion has its own threshold (`thresholds`, stored in
`parameters.thresholds`). It records "accepted" when every `p(meets)` reaches
its threshold, else "unclassified" (outcome `undecided`); `p_include` is the
`p(meets)` of the deciding criterion, the closest to (or furthest below) its
threshold; it never rejects (`p_exclude` stays
null). The status rule mirrors exclusion: it changes unclassified studies and
those this reviewer accepted (accepted, or back to unclassified); rejected
studies, duplicates and studies accepted by someone else keep theirs.

### Library (personal bibliography, independent from reviews)

Everything under `/library/` is scoped to the authenticated user; another
user's folder or document answers `404`.

| Method & path | operationId |
|---------------|-------------|
| `GET/POST /library/folders {name}` · `PATCH /library/folders/{id} {name}` · `DELETE /library/folders/{id}` (documents stay) | `folders_list` · `folders_create` · `folders_rename` · `folders_delete` |
| `POST /library/folders/{id}/documents {ids}` · `POST …/documents/remove {ids}` · `POST …/documents/move {ids, to_folder_id}` | `folders_add_documents` · `folders_remove_documents` · `folders_move_documents` |
| `GET /library/documents?folder_id=&q=&order=&limit=&offset=` (`order`: title, author, year, created_at, `-` to reverse) | `documents_list` |
| `POST /library/documents {BibTeX fields}` · `GET/PATCH/DELETE /library/documents/{id}` · `POST /library/documents/delete {ids}` | `documents_create` · `documents_get` · `documents_update` · `documents_delete` · `documents_delete_batch` |
| `POST /library/import {bibtex, folder_id?}` · `POST /library/import/file` (multipart `file`, `folder_id?`) | `library_import` · `library_import_file` |

### Analytics and exports

| Method & path | operationId |
|---------------|-------------|
| `GET /reviews/{rid}/analytics/selection-by-source` · `GET /analytics/final-by-year` | `analytics_*` |
| `GET /reviews/{rid}/analytics/selection-summary` · `GET /analytics/criteria-usage` · `GET /analytics/studies-by-year` | `analytics_selection_summary` (total, duplicated, unique, accepted, rejected, unclassified, final, the shares — duplicates of the imported, the others of the not duplicated —, per source) · `analytics_criteria_usage` (exclusion criteria by the rejected studies with them and inclusion criteria by the accepted ones, most used first; studies without a criterion) · `analytics_studies_by_year` (not duplicated, per year and status) — what the Data Analysis page shows below its first charts |
| `GET /reviews/{rid}/analytics/funnel` | `analytics_funnel` — rapid reviews (422 otherwise): the selection round by round (`key`: records, title, title_abstract, full_text; `studies`: after duplicates, then those that passed each round, included at the full text; `pending`: the round's studies not decided there yet). `analytics_prisma` also gives `excluded_by_round` in rapid reviews (the records excluded at the title and at the title-and-abstract round) |
| `GET /reviews/{rid}/analytics/quality` · `GET /analytics/extraction` | `analytics_quality` (over the accepted studies: assessed — every question answered —, partly, not yet; with a cutoff, above it and at most it; the fully assessed per score; per question, the studies with each answer and none) · `analytics_extraction` (final selection: studies, done, and per single choice, multiple choice or true/false field the studies per option, most chosen first, answered and unanswered; text, number and date fields left out) — the Quality Assessment and Data Extraction sections of Data Analysis |
| `GET /reviews/{rid}/analytics/prisma` · `PUT /analytics/prisma {not_retrieved_criteria_id}` | `analytics_prisma` (the PRISMA 2020 flow diagram in numbers: records per source — snowballing, manual and other search sessions go to `other_methods`, screened too: its `duplicates`, `screened` and `excluded` (by people, automation, round) are no boxes of the diagram —, duplicates, screened, excluded without a full-text decision with `excluded_by_people` / `excluded_by_automation` — only AI agents rejected them at the screening —, `sought`, `not_retrieved`, `assessed`, `excluded_reports` per criterion, `included` — accepted at the full text —, `awaiting_screening`, `awaiting_full_text`) · `analytics_prisma_settings` (the exclusion criterion meaning "full text not retrieved"; null or 0: none) |
| `GET /reviews/{rid}/export/articles.{csv|xlsx|json}` · `GET /export/extraction.{csv|xlsx|json}?evidence=` | `export_articles` · `export_extraction` (each field followed by a "Field (evidence)" column; `evidence=false` leaves them out) |
| `GET /reviews/{rid}/export/report.docx?sections=name,picoc,…` | `export_report` (section keys in [07-import-export.md](07-import-export.md)) |

## Example session (curl)

```bash
export PARSIFAL_URL=http://localhost:8000/api/v1
export PARSIFAL_TOKEN=pfl_...
H="Authorization: Bearer $PARSIFAL_TOKEN"

curl -s -H "$H" $PARSIFAL_URL/me
RID=$(curl -s -H "$H" -H 'Content-Type: application/json' \
  -d '{"title":"LLM-assisted SLRs"}' $PARSIFAL_URL/reviews | jq .id)
curl -s -H "$H" -H 'Content-Type: application/json' -X PATCH \
  -d '{"objective":"...","population":"researchers","intervention":"LLM tools"}' $PARSIFAL_URL/reviews/$RID
curl -s -H "$H" -X POST $PARSIFAL_URL/reviews/$RID/keywords/import-picoc
curl -s -H "$H" -X POST $PARSIFAL_URL/reviews/$RID/search-string/generate
curl -s -H "$H" -H 'Content-Type: application/json' \
  -d "{\"source_id\": 7, \"bibtex\": $(jq -Rs . < scopus.bib)}" $PARSIFAL_URL/reviews/$RID/articles/import
curl -s -H "$H" "$PARSIFAL_URL/reviews/$RID/articles?status=U&limit=50"
curl -s -H "$H" -H 'Content-Type: application/json' \
  -d '{"ids":[1,2],"status":"A","selection_criteria_id":3}' $PARSIFAL_URL/reviews/$RID/articles/status
curl -s -H "$H" $PARSIFAL_URL/reviews/$RID/overview
curl -s -H "$H" -o report.docx $PARSIFAL_URL/reviews/$RID/export/report.docx
```

The complete end-to-end scenario is encoded in
`parsifal/api/tests/test_e2e_full_review.py`.

## Bootstrap commands

| Command | Purpose |
|---------|---------|
| `manage.py init --username <name> [--email …] [--password …] [--token NAME]` | Migrate, load default sources, create the administrator (random password printed if omitted), optionally print an API token; warns if `SECRET_KEY` is insecure. Safe to re-run. |
| `manage.py create_api_token --user <username> [--name CLI]` | Print a new token for a user. |
| `manage.py load_default_sources` | Idempotent load of the 7 default digital libraries. |

## Not in v1

Review invites by e-mail and adding existing accounts as co-authors; creating
keys or agents through the API (only in the browser).
