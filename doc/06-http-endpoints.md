# 06 — HTTP Endpoint Inventory

This is the complete list of routes exposed by the application, derived from
`parsifal/urls.py` and each app's `urls.py`. It serves two purposes:

1. understand what the web UI can do today;
2. define the **functional contract that the fork's JSON API, CLI and MCP
   tools must cover end-to-end** (see [11-system-design.md](11-system-design.md)).

Conventions used below:

- **Guard** — `L` = `login_required`; `A` = `author_required` (author or
  co-author of the review); `M` = `main_author_required` (author only);
  `–` = none. Guards resolve the review from URL kwargs or from the
  `review-id` parameter — the body's for a POST, the query string's
  otherwise; a request naming two different reviews is refused (400) — and
  set `request.review` (see [02-architecture.md](02-architecture.md)).
- **Method** — the method the view accepts; "GET*" marked a
  **state-changing GET** upstream (no CSRF protection); every Planning one is
  POST now.
- Parameter names are the literal form field names used by the JavaScript.
- "frag" = HTML fragment; "text" = plain-text body; 400 = `HttpResponseBadRequest`
  (usually empty) on any exception.

## 1. Authentication and accounts

| Path | Method | Guard | Purpose |
|------|--------|-------|---------|
| `/login/`, `/logout/`, `/password_change/`, `/password_change/done/`, `/password_reset/`, `/password_reset/done/`, `/reset/<uidb64>/<token>/`, `/reset/done/` | GET/POST | – | `django.contrib.auth.urls` with templates in `templates/registration/`. Login accepts username **or** e-mail (custom backend). |
| `/login/success/` | GET | L | Redirect to `/<username>/`. |
| `/signup/` | GET/POST | – | `SignUpView`; fields `username`, `email`, `password1`, `password2`, hidden `invite` (uuid). Since phase 1: 403 unless `PARSIFAL_ALLOW_SIGNUP` or a pending invite code is given; reCAPTCHA removed. The cover page posts `password2 = password1`. |
| `/signin/` | GET | – | Redirect to login. |
| `/settings/` → `/settings/profile/` | GET/POST | L | `ProfileForm`: `first_name`, `last_name`, `public_email`, `location`, `url`, `institution`. |
| `/settings/emails/` | GET/POST | L | `UserEmailForm.email` (unique, case-insensitive). |
| `/settings/picture/` | GET | L | Picture page. |
| `/settings/upload_picture/` | POST multipart | L | `picture` file → saves `<MEDIA_ROOT>/profile_pictures/<username>_tmp.jpg`, resizes to 560 px wide. |
| `/settings/save_uploaded_picture/` | POST | L | `x`, `y`, `w`, `h` → crops to 200×200 `<username>.jpg`; returns image URL text. |
| `/admin/` | | staff | Django admin. Registered: `reviews.Review`, `invites.Invite`, `core.Media`, `blog.Entry`, `help.Category`/`help.Article`. No admin for `library`, `accounts`/`Profile`, `activities`. |

## 2. Public / SaaS pages (removed in phase 1, ADR-003 — kept for reference)

| Path | Method | Guard | Purpose |
|------|--------|-------|---------|
| `/` | GET | – | Cover + sign-up form for anonymous users; home with review list, follow feed and latest blog entry when logged in. |
| `/about/` | GET | – | Static template. |
| `/blog/`, `/blog/<slug>/` | GET | – | Blog entries. |
| `/help/`, `/help/search/?q=`, `/help/<slug>/` | GET | – | Help articles. |
| `/activity/follow/`, `/activity/unfollow/` | GET* | L | `user-id`. |
| `/activity/update_followers_count/` | GET | – | `user-id` → count text. |
| `/<username>/following/`, `/<username>/followers/` | GET | – | Lists. |
| `/sitemap.xml`, `/robots.txt` | GET | – | |

## 2b. Added by the fork

| Path | Guard | Purpose |
|------|-------|---------|
| `/docs/`, `/docs/<slug>/` | – | In-app documentation of the new features (phase 9). |
| `/settings/tokens/`, `/settings/tokens/<id>/revoke/`, `/settings/tokens/<id>/delete/` (revoked only), `/settings/agents/<id>/` (deactivate, activate, delete) | L | API keys and agents (Settings → API keys). |
| `/settings/integrations/` (save/test/remove the Jev key, default model from Jev's list), `/settings/integrations/models/` (POST `api_key`: JSON list of Jev's models for a key being typed) | L | Integrations. |
| `/settings/library-access/` (POST `action` save with `address` — the proxy's or any page opened through it —, or remove) | L | Library access: the proxy behind the study window's *Via CAPES* link. |
| `/api/v1/...` | token or session | JSON API — [14-api.md](14-api.md). |
| ~~`/media/<path>`~~ | – | No longer served: nothing public is uploaded, and the studies' PDFs live apart (`/reviews/conducting/articles/<id>/pdf/`). |

## 3. Reviews — lifecycle and membership

> 2026-10-16 (ADR-008): invites, `transfer`, the Scopus endpoints, picture
> upload/crop and public `/<username>/` pages were removed; `/<username>/`
> now serves only the logged-in user's own list and co-authors are managed at
> `/<username>/<review_name>/settings/access/`.

| Path | Method | Guard | Inputs | Output |
|------|--------|-------|--------|--------|
| `/<username>/` | GET | – | | Review list of that user (author + co-author), pending invites. |
| `/reviews/new/` | GET/POST | L | `title` (≤255, required), `description` (≤500) | Creates review with generated slug; redirect to review page. |
| `/<username>/<review_name>/` | GET/POST | A | `ReviewForm`: `title`, `description` | Review overview page. |
| `/reviews/save_description/` | POST | A | `review-id`, `description` (≤500) | text message / 400 with message if too long. |
| `/<username>/<review_name>/settings/` | GET/POST | M | `name` (slug; collisions suffixed) | Rename URL. |
| `/review_settings/transfer/` | POST | M | `review-id`, `transfer-user` (username) | New author = target; old author becomes co-author. |
| `/<username>/<review_name>/settings/delete/` | POST | M | | Deletes review and its non-default sources (atomic). |
| `/<username>/<review_name>/settings/backups/` | GET/POST | M | `action` create / upload (`file`) / restore / delete (`backup_id`) | The review's backups kept on the server (`services/review_backups.py`); `…/backups/<id>/download/` sends the `.tar.gz`. |
| `/reviews/import/` | POST | L | `file` (a review backup) | A new review from it, the user its main author; redirect to the review page. |
| `/<username>/<review_name>/history/` | GET | A | `area`, `action`, `actor`, `via`, `since`, `until`, `q`, `study`, `amendments`, `page`, `per-page` | The review's History (`services/history.py`): every change, newest first, grouped by day, with the details of each. |
| `/<username>/<review_name>/settings/reset-selection/` | POST | M | `reviewer_ids` (repeated) | Back to the start of study selection (`services/selection.py`); redirects to the study selection page with the counts. |
| `/reviews/remove_author/` | POST | M | `review-id`, `user-id` | Remove co-author. |
| `/reviews/leave/` | POST | A | `review-id` | Current user leaves co-authorship. |
| `/<username>/<review_name>/settings/invites/` | GET/POST | M | `invitee` (user id among people you follow) **xor** `invitee_email` | Create `Invite`, send e-mail with `/invites/<code>/` link. |
| `/<username>/<review_name>/settings/invites/<id>/delete/` | POST | M | | Delete pending invite. |
| `/invites/` | GET | L | | Pending invites for current user. |
| `/invites/<id>/accept/`, `/invites/<id>/reject/` | POST | L (invitee) | | Accept → added to `co_authors`. |
| `/invites/<uuid:code>/` | GET | – | | Public invite landing page (masked e-mail). |

## 4. Planning phase

Pages (guard A, GET): `/<u>/<r>/planning/` → redirect, `/planning/protocol/`,
`/planning/quality/`, `/planning/extraction/`.

Action endpoints, all under `/reviews/planning/`, guard **A** unless noted.
Every object id must belong to the review named by `review-id`; another
review's id is a 404 (400 in the views that catch errors) and nothing changes.

| Endpoint | Method | Inputs | Output / side effect |
|----------|--------|--------|----------------------|
| `save_objective/` | POST | `review-id`, `objective` (≤1000) | text; 400 with message if too long |
| `save_picoc/` | POST | `review-id`, `population`, `intervention`, `comparison`, `outcome`, `context` (each truncated to 200) | empty |
| `save_question/` | POST | `review-id`, `question-id` (`None` to create), `description` (≤500) | frag `partial_planning_question.html` |
| `add_or_edit_question/` | POST | `review-id`, `question-id` | frag form |
| `save_question_order/` | POST | `review-id`, `orders` = `"id:order,id:order,…"` | empty; ids of another review → 400, nothing saved |
| `remove_question/` | POST | `review-id`, `question-id` | empty |
| `import_pico_keywords/` | POST | `review-id` | Splits each PICO field on `,`, creates `Keyword(related_to=P/I/C/O)` for new terms; frag of new keywords |
| `add_keyword/` | GET (form) / POST (save) | `review-id`; `KeywordForm` (`description`, `related_to`) + synonym formset `synonym-N-description` | JSON `{status: new|ok|validation_error, html}` |
| `edit_keyword/` | GET/POST | `review-id`, `keyword-id` + same forms (inline formset of synonyms) | JSON |
| `remove_keyword/` | POST | `review-id`, `keyword-id` | empty; deletes synonyms |
| `generate_search_string/` | GET | `review-id` | text `("k" OR "s") AND ("k2" OR …)` grouped by PICO category |
| `save_generic_search_string/` | POST | `review-id`, `search-string` | empty; upserts `SearchSession(source=None)` |
| `suggested_sources/` | GET | `review-id` | frag rows of default sources not yet attached |
| `add_suggested_sources/` | POST | `review-id`, `source-id` (multi, default libraries only) | frag rows |
| `save_source/` | POST | `review-id`, `source-id` (optional, one of the review's custom sources), `name` (≤100), `url` (≤200) | Creates or edits a `Source` and attaches it (`services.protocol`; default libraries cannot be edited → 400); frag `<tr>` |
| `remove_source/` | POST | `review-id`, `source-id` (one of the review's sources) | Detaches; default source → deletes review articles + search string from it; custom → deletes `Source` row |
| `add_criteria/` | POST | `review-id`, `criteria`, `criteria-type` (`I`/`E`) | frag `<option>` |
| `remove_criteria/` | POST | `review-id`, `criteria-ids` (csv) | empty |
| `save_inclusion_rule/` | POST | `review-id`, `inclusion-rule` (`all`/`any`) | the rule's label, or 400 with the reason; whether a study must meet all the inclusion criteria or one (Include and Screen with AI follow it) |
| `save_snowballing/` | POST | `review-id`, `snowballing` (`on`), `snowballing-directions` (`both`/`backward`/`forward`), `snowballing-iterations` (empty: no limit) | empty, or 400 with the reason (a change the review's collections contradict) |
| `add_quality_assessment_question/` | GET | | frag empty form |
| `edit_quality_assessment_question/` | GET | `review-id`, `quality-question-id` | frag form |
| `save_quality_assessment_question/` | POST | `review-id`, `quality-question-id` (`None`/id), `description` | frag |
| `save_quality_assessment_question_order/` | POST | `review-id`, `orders` | empty |
| `remove_quality_assessment_question/` | POST | `review-id`, `quality-question-id` | empty |
| `add_quality_assessment_answer/` | GET | | frag empty form |
| `edit_quality_assessment_answer/` | GET | `review-id`, `quality-answer-id` | frag |
| `save_quality_assessment_answer/` | POST | `review-id`, `quality-answer-id`, `description`, `weight` (float; `,`→`.`; invalid → 0.0) | frag |
| `remove_quality_assessment_answer/` | POST | `review-id`, `quality-answer-id` | empty |
| `add_suggested_answer/` | POST | `review-id` | Creates Yes/Partially/No (1/0.5/0) if none exist; frag rows; else 400 |
| `calculate_max_score/` | GET | `review-id` | text number |
| `save_cutoff_score/` | POST | `review-id`, `cutoff-score` (float) | text |
| `add_new_data_extraction_field/` | GET | | frag empty form |
| `edit_data_extraction_field/` | GET | `review-id`, `field-id` | frag |
| `save_data_extraction_field/` | POST | `review-id`, `field-id` (`None`/id), `description`, `field-type` (`B/S/F/I/D/O/M`), `lookup-values` (newline-separated) | frag; type change clears values; lookups synced |
| `save_data_extraction_field_order/` | POST | `review-id`, `orders` | empty |
| `remove_data_extraction_field/` | POST | `review-id`, `field-id` | empty |

## 5. Conducting phase

Pages (guard A, GET): `/<u>/<r>/conducting/` → redirect, `/conducting/search/`,
`/conducting/import/`, `/conducting/studies/?source=<id>`, `/conducting/snowballing/` (the seeds by iteration with their collections; only when the protocol has snowballing, otherwise a redirect to Planning → Snowballing),
`/conducting/quality/?order=title|-title|year|-year&show=all|done|pending|above|below&q=&page=&per-page=`,
`/conducting/extraction/?tab=todo|done|all&q=&page=&per-page=` (`part=list`: only the studies and the pager),
`/conducting/analysis/?section=selection|quality|extraction`.
Each page computes `steps_messages` (prerequisites not yet met) and only
renders its tool when `finished_all_steps`.

Action endpoints under `/reviews/conducting/`, guard **A** unless noted:

| Endpoint | Method | Inputs | Output / side effect |
|----------|--------|--------|----------------------|
| `add_source_string/` | POST | `review-id`, `source` (multi ids) | Creates empty `SearchSession` per source; redirect |
| `save_source_string/` | POST | `review-id`, `source-id`, `search_string` | empty |
| `import_base_string/` | POST | `review-id`, `source-id` | Copies generic string into the source session; text |
| `remove_source_string/` | POST | `review-id`, `source-id` | Deletes session; redirect |
| `search_scopus/` | GET | `review-id`, `query`, `count`=25, `start`=0 | JSON from Elsevier; 400 text on invalid query / quota |
| `search_science_direct/` | GET | | always 404 |
| `import/bibtex_file/` | POST multipart | `review-id`, `source-id`, `bibtex` (.bib/.bibtex) | Creates `Article`s; redirect with counts |
| `import/bibtex_raw_content/` | POST | `review-id`, `source-id`, `bibtex_file` (text) | same |
| `import/clear/` | POST | `review-id`, `source-id` | redirect to import page; deletes every study of the source |
| `snowballing/import/` | POST multipart | `review-id`, `seed-id`, `direction` (`backward`/`forward`), `tool`, `collected-at`, `bibtex` (.bib) or `none-found=on` | `services.snowballing.import_collection`; a message, back to the seed on *Snowballing* |
| `snowballing/delete/` | POST | `review-id`, `collection-id`, `seed-id` | `services.snowballing.delete_collection` (only while none of its studies was screened); a message, back to *Snowballing* |
| `new_article/` | GET | `review-id`, `source-id` | frag empty article form |
| `source_articles/` | GET | `review-id`, `source-id` (`None` = all), the filters of `services.study_filters` (`status` U/A/R/D, several `U,R`, `ALL` or none: any; `criteria`, `full_text`, `abstract`, `doi`, `comments`, `year_from`, `year_to`, `document_type`, `language`, `journal`, `origin`, `ai`, `ai_min`, `ai_max`, `decided_by`, `pending_for`, `included_by`, `excluded_by`, `conflict`; a wrong value → 400), `q` (title, DOI, BibTeX key, authors, keywords or abstract), `starred` (`1`: only the starred), `order` (a column, `-` reverses it), `page`, `per-page` (10, 25 — the default —, 50 or 100; kept in the session), `part` (`list`: only the table and its pager) | frag of a source's tab: its controls and the page of studies with a star column and a pager; filters, search and order apply to the whole list, on the server; 400 text for an unknown status or order |
| `article_details/` | GET | `review-id`, `article-id` | frag details form (tabs Details, Comments, Full text, Reviewers); its star is moved to the window's title |
| `study/` | GET | `review-id`, `article-id` | frag of the study window of Quality Assessment and Data Extraction: details, abstract, comments and Full text (PDF upload/replace/remove), links to the study; nothing that screens it; opens on the full text when there is one |
| `article_star/` | POST | `review-id`, `article-id`, `starred` (`1` star, `0` unstar) | frag of the study's star (list column and window title); status untouched |
| `articles/<article_id>/pdf/` | GET | — (L; 404 unless a member of the article's review and the article has a PDF) | The study's PDF, inline: sent from the server when kept in `<data dir>/files`, or a redirect to a signed bucket link that expires. `X-Frame-Options: SAMEORIGIN` (the Full text tab frames it) |
| `article_pdf/upload/` | POST multipart | `review-id`, `article-id`, `pdf` | frag Full text tab; replaces the previous PDF; 400 text when not a PDF or too big |
| `article_pdf/remove/` | POST | `review-id`, `article-id` | frag Full text tab; 400 text when there is no PDF |
| `save_study_columns/` | POST | `review-id`, `columns` (repeated keys, in order: star, bibtex_key, title, author, journal, year, source, doi, document_type, language, publisher, criteria, ai_relevance, created_by, created_at, updated_by, updated_at, status) | JSON `{columns}` or 400 `{error}`; the columns of the study list for the user (`Profile.study_columns`) |
| `save_article_details/` | POST | `review-id`, `article-id` (`None` to create; then `source-id`), `bibtex-key`, `title`, `author`, `journal`, `year`, `pages`, `volume`, `abstract`, `document-type`, `doi`, `url`, `affiliation`, `author_keywords`, `keywords`, `publisher`, `issn`, `language`, `note`, `comments`, `status` (`U/R/A/D`), `selection_criteria` (id or empty) | frag `<tr>`; sets `updated_by` |
| `multiple_articles_action/accept/` · `reject/` · `unclassify/` · `duplicated/` · `remove/` | POST | `review-id`, `article_ids` (`"1|2|3"`); or `select-all=filter` with the list's `source-id`, `status`, `q`, `starred` (every study of the list, every page) | Bulk status update / delete, scoped to review |
| `find_duplicates/` | GET | `review-id` | frag duplicate groups (DOI / title) |
| `resolve_duplicated/` | POST | `article-id` | status `D` (checks review membership) |
| `resolve_all/` | POST | `review-id` | Marks all but first of each group `D`; csv of ids |
| `export_results/` | POST | `review-id` | `articles.xls` |
| `ai_screening/` | GET | `review-id`, `phase` (exclusion, default, inclusion or screen), optional `run-id`, optional `defaults` | frag of the *Exclude with AI* / *Include with AI* / *Screen with AI* window (setup form prefilled with every setting of the review's last run of the action; with `defaults`, Parsifal's (*Restore defaults*); with `run-id`, that run's, in its action, for *Run again*; or a pointer to Settings → Integrations / Planning) |
| `ai_screening/start/` | POST | `review-id`, `context-<field>` (title, objective, research_questions, population, intervention, comparison, outcome, context), `guidance`, `template` (the request to Jev as JSON text), `threshold` (exclusion and screen: to reject), `threshold-I1`… (inclusion and screen: to accept), `source-id` (empty = all), `statuses` (repeated: U, R, A, D), `criteria` (repeated criteria ids, with `criteria-sent=1`: the criteria sent), `reviewer-id`, `model`, `phase` | JSON `{run}` or 400 `{error}`; opens a `ScreeningRun` |
| `ai_screening/preview/` | POST | the fields of `ai_screening/start/` that shape the request (`phase`, `model`, `context-<field>`, `guidance`, `template`, `source-id`, `statuses`, `criteria`), optional `article-id` | JSON `{article: {id, title}, request: {model, state, questions}}` or 400 `{error}`; what a run would send about the first study in scope; nothing is sent |
| `ai_screening/step/` | POST | `review-id`, `run-id` | JSON `{run, results[]}`; screens the next 64 studies, up to 32 at a time; also continues an interrupted run (the window offers it) |
| `ai_screening/impact/` | POST | `review-id`, `reviewer-id`, `phase`, `source-id`, `statuses` | JSON `{studies, decisions, classified, confirm, message, …}` or 400 `{error}`; what the run would rewrite, asked by *Start screening* (when `confirm`, the button becomes *Start anyway*) |
| `ai_runs/` | GET | `review-id` | frag of the *AI runs* window: the runs, newest first, with how much of each still stands and Details, Run again, Undo (on the latest run) |
| `ai_runs/run/` | GET | `review-id`, `run-id` | frag: one run's settings and Jev's answer for each study |
| `ai_runs/undo/` | GET · POST | `review-id`, `run-id` | GET: frag of what undoing the run would do, with a confirmation checkbox; POST: undoes it and returns the list frag with what was done; 400 with the reason when it cannot be undone (only the latest run can) |
| `save_quality_assessment/` | POST | `review-id`, `article-id`, `question-id`, `answer-id` (empty: clear the answer, as when the chosen answer is clicked again) | Upsert or delete the assessment (scoped to the review); text score |
| `quality_assessment_detailed/` | GET | `review-id`, `q` (title), `show` (all, done, pending, above, below the cutoff), `order` (title/year, `-` reverses; kept in the session), `page`, `per-page` (kept in the session), `part` (`list`: only the studies and the pager) | frag Detailed tab: a closed panel per study with its progress, score and a link to its window |
| `quality_assessment_summary/` | GET | `review-id` | frag |
| `save_data_extraction/` | POST | `article-id`, `field-id`, `value` | Upsert + `set_value`; empty; 400 with error text on coercion failure (checks `article.review`) |
| `save_data_extraction_evidence/` | POST | `review-id`, `article-id`, `field-id`, `evidence` | `services.extraction.set_evidence`; empty; 400 with the error text |
| `save_data_extraction_status/` | POST | `review-id`, `article-id`, `action` (`mark_as_done` / other) | toggles `finished_data_extraction` (`services.extraction.mark_done`, scoped); 400 while a value has no evidence |
| `clear_data_extraction/` | POST | `review-id`, `article-id` (empty: every study), `field-ids` (the fields checked), `what` (`values` or `evidence`), `tab` | `services.extraction.clear_values` (*Delete Data* window); a message, back to the tab |
| `export_data_extraction/` | POST | `review-id` | `data_extraction.xls` (final selection, each field followed by its evidence) |
| `articles_selection_chart/` | GET | `review-id` | text `Source:total:accepted,…` (guard A since phase 0) |
| `save_prisma_settings/` | POST | `review-id`, `not-retrieved-criteria-id` (empty: none) | JSON: the PRISMA diagram's numbers (`analytics.prisma`) |
| `articles_per_year/` | GET | `review-id` | text `year:count,…` for final selection (guard A since phase 0) |

## 6. Reporting phase

| Path | Method | Guard | Inputs | Output |
|------|--------|-------|--------|--------|
| `source_articles/`, `multiple_articles_action/<action>/`, `article_details/`, `save_article_details/` (rapid reviews) | GET/POST | A | `round` (`title`, `title_abstract`, `full_text`), `round-state` (`pending`, `decided`) | Round mode of Study Selection: the list of the round (`studies.in_round`; the title round leaves the abstract column out and hides the study's abstract behind a click), and a status given (bulk, or in the study's window) is also the user's decision at the round, in the same History event |
| `/reviews/planning/add_criteria/`, `save_criteria/`, `save_criteria_order/`, `remove_criteria/` | POST | A | `criteria-type`, `criteria`; `criteria-id`; `ids` ("3,1,2", one type); `criteria-ids` | The criteria lists of the Protocol (`services.protocol`); add and save return the criterion's row with its code |
| `/<u>/<r>/settings/codes/` | GET/POST | M | POST `action` prefixes (`prefix-question`, `prefix-inclusion`, `prefix-exclusion`, `prefix-quality`, `prefix-extraction`) or strip (`keys`) | The codes of the review (`services/codes.py`) |
| `/<u>/<r>/planning/rapid/` | GET/POST | A | POST `applied-<key>` (on), `notes-<key>` for each item, `action` save / draft | Rapid Review Checklist (rapid reviews; 404 otherwise); draft also adds the threats of the concessions (`services/rapid.py`) |
| `/reviews/planning/save_protocol_fields/` | POST | A | `review-id`; any of `demand`, `demand_notes`, `practical_problem`, `practical_context`, `stakeholder_roles`, `started_on`, `deadline`, `selection_procedure`, `synthesis_strategy` | `services.reviews.update_review`; empty / 400 with the error text |
| `/<u>/<r>/reporting/` | GET | A | | redirect to Threats to Validity |
| `/<u>/<r>/reporting/threats/` | GET/POST | A | GET `edit` (a threat's id: its form in place); POST `action` add / update / remove, `threat-id`, `title`, `category`, `description`, `mitigation` | Threats to Validity (`services/threats.py`), by type; POST redirects back with a message |
| `/<u>/<r>/reporting/manuscripts/` | GET/POST | A | GET `edit` (a manuscript's id); POST `action` add / update / remove (`manuscript-id`, `name`, `description`), upload (`manuscript-id`, `file`, `notes`), remove-version (`version-id`) | Manuscripts (`services/manuscripts.py`), each with its versions; POST redirects back with a message |
| `/reviews/reporting/manuscripts/<version_id>/file/` | GET | A | `download` | The version's file: a PDF inline (framed by the page's viewer; `X-Frame-Options: SAMEORIGIN`), anything else or `download` as an attachment; with a bucket, a redirect to a link of it |
| `/<u>/<r>/reporting/export/` | GET | A | | Section checklist page |
| `/reviews/reporting/download_docx/` | GET | A | `review-id`, `export` (multi: section keys listed in [07-import-export.md](07-import-export.md)) | `<name>.docx` |

## 7. Library

All guard **L**, under `/library/`:

| Endpoint | Method | Inputs | Output |
|----------|--------|--------|--------|
| `` (index) | GET | `q` (title contains), `o` (title/author/year ±), `p` (page, 100/page) | page |
| `folders/<slug>/` | GET | same | page scoped to folder (no ownership check) |
| `shared/<slug>/` | GET | same | page scoped to shared folder |
| `new_folder/` | POST | `name` (≤50, unique per user), `user` | JSON `{folder:{id,name,slug}}` / 400 JSON errors |
| `edit_folder/` | POST | `id`, `name`, `delete`=`delete` to remove | redirect |
| `new_shared_folder/` | POST | `name` | JSON |
| `new_document/` | GET / POST | `DocumentForm` (all BibTeX fields) | JSON `{status, html|redirect_to}` |
| `documents/<id>/` | GET / POST | `DocumentForm` | JSON (no ownership check) |
| `list_actions/` | POST | `action` ∈ `move|copy|remove_from_folder|delete_documents`, `document` (multi), `select-all-pages`=`all`, `querystring`, `active-folder-id`, `action-folder-id`, `redirect` | redirect |
| `move/`, `copy/`, `remove_from_folder/`, `delete_documents/` | POST | same as above | redirect |
| `import_bibtex/` | POST multipart | `bibtex`, `add-to-folder-id`, `redirect` | redirect |

## 8. Coverage map for the fork's API (implemented in phase 3 — see [14-api.md](14-api.md))

Every row in sections 3–7 maps to one or more API operations. Rows marked
"no review scoping" or "no auth" must be fixed in the service layer rather than
reproduced. Rows in section 2 are dropped. A first grouping of resources:

| Resource | Operations needed |
|----------|-------------------|
| reviews | list, create, get, update (title, description, objective, PICOC, cutoff, name), delete, transfer, members (list/add/remove) |
| research questions | list, create, update, delete, reorder |
| keywords | list, create (with synonyms), update, delete, import-from-PICOC, generate-search-string |
| search strings | get/set generic; per-source list/set/delete/copy-from-generic |
| sources | list defaults; list/add/create/remove for a review |
| selection criteria | list, create, delete |
| QA questions / answers | list, create, update, delete, reorder; suggested answers; max score |
| extraction fields | list, create, update (with lookups), delete, reorder |
| articles | list (filter by source/status/search), create, get, update, delete; bulk status; import BibTeX; find/resolve duplicates; export |
| quality assessments | get per article; set answer; summary |
| data extraction | get per article; set value (set semantics for select-many) and its evidence; mark done/undone (done only with the evidence of each value); export |
| analytics | per-source counts; per-year counts |
| reports | generate DOCX with sections |
| library | documents CRUD, folders CRUD, import BibTeX — done 2026-10-16 (`/api/v1/library/…`) |
| auth | API tokens for the current user |
