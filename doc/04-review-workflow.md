# 04 — The Review Workflow

How a researcher uses Parsifal today, step by step, with the code that
implements each step and the guideline section it comes from
(K = Kitchenham & Charters 2007, section numbers as in the guidelines).
Endpoint details are in [06-http-endpoints.md](06-http-endpoints.md).

```
 Review ──► Planning ──────────────► Conducting ─────────────────────────► Reporting
 create     protocol                 search strings per source            export .docx
 title      objective, PICOC         import studies (BibTeX / Scopus)     export .xls
 descr.     research questions       study selection (A / R / D)
            keywords + synonyms      duplicates
            generic search string    quality assessment (score, cut-off)
            sources                  data extraction (final selection)
            inclusion/exclusion      data analysis (charts)
            QA checklist
            extraction form
```

## 0. Create a review

- UI: `/reviews/new/` (`reviews.views.new`) — `title`, `description`.
- Slug `name` generated from the title; unique per author. The review URL is
  `/<username>/<name>/`.
- The creator is `author`; co-authors join through invites
  (`/<u>/<r>/settings/invites/`), K 5.4 "study selection procedures — how many
  assessors".
- Review overview page (`reviews/review.html`) edits title/description;
  settings page renames the slug, transfers ownership, deletes.

## 1. Planning — build the protocol (K 5)

Page `/<u>/<r>/planning/protocol/` (`planning/protocol.html`), sections
saved independently via AJAX:

| Step | Guideline | UI / code | Stored as |
|------|-----------|-----------|-----------|
| 1.1 Objective | K 5.4 "Background / rationale" | `save_objective` (≤1000 chars) | `Review.objective` |
| 1.2 PICOC | K 5.3.2 question structure (Population, Intervention, Comparison, Outcome, Context) | `save_picoc` | `Review.population…context` |
| 1.3 Research questions | K 5.3 | `save_question`, `save_question_order`, `remove_question` | `Question` |
| 1.4 Keywords and synonyms | K 6.1.1 "derive major terms from the questions… identify synonyms… use Boolean OR/AND" | `import_pico_keywords` (split PICO fields on commas), `add_keyword`/`edit_keyword` with synonym formset | `Keyword` (+ `synonym_of`) |
| 1.5 Generic search string | K 6.1.1 | `generate_search_string` builds `("k" OR "s") AND (…)` per PICO group; user edits and `save_generic_search_string` | `SearchSession(source=None)` |
| 1.6 Sources | K 6.1.1 resources, 6.1.4 "rationale for the digital libraries" | `suggested_sources` + `add_suggested_sources` (7 defaults) or `save_source` (custom name/url); `remove_source` | `Review.sources` |
| 1.6.1 Snowballing | Wohlin 2014 §3 (optional) | `save_snowballing`: on or off, directions, iterations (empty: until an iteration includes no new study) | `Review.snowballing*` |
| 1.7 Selection criteria | K 6.2.1 inclusion/exclusion criteria | `add_criteria` (`I`/`E`), `remove_criteria` | `SelectionCriteria` |

Page `/<u>/<r>/planning/quality/` (`quality_assessment_checklist.html`):

| Step | Guideline | UI / code | Stored as |
|------|-----------|-----------|-----------|
| 1.8 QA questions | K 6.3.2 development of quality instruments (checklists; Tables 5–6) | `save_quality_assessment_question`, order, remove | `QualityQuestion` |
| 1.9 QA answers with weights | K 6.3.3 "using the quality instrument" (Y/P/N scoring, cf. Appendix 3: Y=1, P=0.5, N=0) | `save_quality_assessment_answer`, `add_suggested_answer` | `QualityAnswer` |
| 1.10 Cut-off score | K 6.3.3 (quality as inclusion threshold) | `calculate_max_score` (= #questions × max weight), `save_cutoff_score` | `Review.quality_assessment_cutoff_score` |

Page `/<u>/<r>/planning/extraction/` (`data_extraction_form.html`):

| Step | Guideline | UI / code | Stored as |
|------|-----------|-----------|-----------|
| 1.11 Data extraction form | K 6.4.1–6.4.2 "forms must collect all information needed to address the review questions"; electronic forms | `save_data_extraction_field` with type (boolean, string, float, integer, date, select-one, select-many) and lookup values; order; remove | `DataExtractionField`, `DataExtractionLookup` |

What K 5.4 lists for a protocol but Parsifal does **not** model: study
selection *procedures* (number of assessors, disagreement resolution), data
*synthesis* strategy, dissemination strategy, timetable, protocol evaluation
(K 5.5). See [10-methodology.md](10-methodology.md).

## 2. Conducting (K 6)

Each conducting page lists unmet prerequisites (`steps_messages`) and only
shows its tool when all are met.

### 2.1 Search — `/<u>/<r>/conducting/search/`

- Add a search-string slot per source (`add_source_string`), copy the generic
  string (`import_base_string`), adapt and save (`save_source_string`).
- For a source named *Scopus* and when `ELSEVIER_API_KEY` is set: run the
  query against the Scopus API (`search_scopus`), browse results and push them
  into the review (JS → `import_bibtex_raw_content`).
- K 6.1.4 (document the search): the date of search of each source is set on
  Import Studies (below); the search type, years covered and number of
  results only through the API, CLI and MCP (`source_search_update`).

### 2.2 Import studies — `/<u>/<r>/conducting/import/`

- Upload a `.bib`/`.bibtex` per source (`import_bibtex`) or paste raw BibTeX
  (`import_bibtex_raw_content`). Field mapping in
  [07-import-export.md](07-import-export.md). Each entry becomes an `Article`
  with `status = U` (unclassified) and `created_by` the importer.
- Count per source shown on the page; `export_results` downloads all articles
  as `.xls`.
- **Date of Search** per source (`SearchSession.searched_at`, K 6.1.4, PRISMA
  2020 item 6): a date input in each row, saved as soon as it changes
  (`save_searched_at`, POST; empty clears it). The API and CLI list the same
  table (`source_imports_list`, `source imports`) and take the date with an
  import (`searched_at` on `articles_import` / `articles_import_file`).

### 2.3 Study selection — `/<u>/<r>/conducting/studies/`

K 6.2.2 "study selection process": multi-stage, titles/abstracts first then
full text; K 6.2.3 reliability with two assessors.

- Tabs per source list articles (`source_articles`), a page at a time (25 by
  default, up to 100; the size is kept in the session): the filters (chips
  added from "+ Filter", `services.study_filters`: status, criterion, full
  text, abstract, DOI, comments, year, document type, language, journal,
  origin, reviewers' decisions and disagreement, AI screening and relevance;
  chips AND, values in a chip OR), the search (title, DOI, BibTeX key,
  authors, keywords, abstract) and the star filter, and the headings sort, the
  whole list on the server; the filters are kept in the address bar.
  Clicking opens a modal (`article_details`) with the full record, `status`,
  `selection_criteria` (reason) and `comments`; keyboard navigation and the
  modal's Previous/Next go on to the next page at its ends.
- Save: `save_article_details` (whole form, including bibliographic edits).
- Bulk: select rows → accept / reject / unclassify / mark duplicated / remove
  (`multiple_articles_action_*`).
- Duplicates: `duplicate_report` groups non-duplicated articles by normalised
  DOI or by title slug (Unicode dashes unified). Same title with different DOIs
  is reported as a conflict and not grouped; same DOI with very different
  titles is grouped but flagged `needs_review`. `resolve_duplicated` marks one;
  `resolve_all` keeps the first of each group and skips flagged groups.
- BibTeX import: keys with spaces (Scopus) are kept as-is; entries the parser
  cannot read are counted in `failed` and named in `warnings`.
- Manual add: `new_article` + `save_article_details(article-id=None)`.
- Single consolidated decision per article (`Article.status`) — **no
  per-reviewer decisions and no agreement statistics** (K 6.2.3 Kappa).

### 2.3.1 Snowballing — `/<u>/<r>/conducting/snowballing/`

Wohlin 2014 §3; Wohlin et al. 2022 §5 (database search, then snowballing on
the included studies). Only when the protocol has it (Planning → Snowballing,
step 1.6.1): the tab shows then, numbered 4, and the page follows the
protocol's directions and iterations; otherwise the URL leads to that section.

- By iteration, the seeds: the studies included (accepted with a decision at
  the full text) that the iteration before found — the search's, for the
  first. Each seed has a Backward cell (its references) and a Forward cell
  (the studies citing it), with its collections and an *Import* button.
- *Import* (`snowballing/import/`): the tool the BibTeX was exported from, the
  date of the collection and the .bib file, or "The tool listed none". Entries
  the review has (any status; same DOI, or same title unless both DOIs differ)
  are only counted; the others become unclassified studies of the snowballing
  source (created as "Snowballing" when there is none), screened in Study
  Selection like the others. The iteration is the seed's plus one.
- Each iteration says what it found (included, rejected, to decide) and, when
  both directions of every seed were collected and none was included, that the
  snowballing ends there. A collection is deleted with its studies only while
  none was screened. The screening and study windows say where a study came
  from (seed, direction, iteration, tool, date).

### 2.4 Quality assessment — `/<u>/<r>/conducting/quality/`

Prerequisites: sources, imported articles, ≥1 accepted article, QA questions
and answers.

- Per accepted article, a panel with a table question × answer
  (`build_quality_assessment_table`), closed until its heading is clicked
  (Expand all / Collapse all), with how many questions are answered, the
  score and a "Study" link to the study window (details, abstract, full
  text). Clicking an answer calls `save_quality_assessment` and returns the
  new score (Σ weights); clicking the chosen answer again clears it. A page
  at a time (25 by default, up to 100); the title search, "Show" (all,
  done, pending, above/below the cutoff) and the order (title/year, kept in
  session) filter the whole list on the server.
- Summary tab (`quality_assessment_summary`).
- The score feeds the **final selection**: accepted articles with
  `score > cutoff` when a checklist exists and `cutoff > 0`
  (`Review.get_final_selection_articles`).
- `QualityAssessment.user` is never recorded (K 6.3.3 recommends ≥2 assessors
  or test–retest).

### 2.5 Data extraction — `/<u>/<r>/conducting/extraction/`

Prerequisites: sources, articles, ≥1 accepted article, ≥1 extraction field.

- For each final-selection article, one panel with one input per field
  (`build_data_extraction_table`), closed until its heading is clicked, with
  how many fields have a value and a "Study" link to the study window; a
  page at a time, searched by title; each change posts `save_data_extraction`
  (typed coercion in `DataExtraction.set_value`); under each input, the
  value's **evidence** (where the study supports it: the passage, its page,
  the figure or table) posts `save_data_extraction_evidence`; a value without
  evidence is flagged and the heading counts them; "mark as done" toggles
  `finished_data_extraction` (`save_data_extraction_status`), refused while a
  value has no evidence. Tabs todo/done/all. *Delete Data* (by *Export
  Data*, and at the foot of each study's form) deletes the extracted values
  with their evidence, or only the evidence, of every study or one, of the
  fields checked (`clear_data_extraction`); the form and its fields stay.
- `export_data_extraction` → `.xls` matrix article × field, each field
  followed by its evidence.
- K 6.4.2 standard items (reviewer name, extraction date, notes) are not
  captured; `DataExtraction.user` is never set.

### 2.6 Data analysis — `/<u>/<r>/conducting/analysis/`

Three sections, chosen with pills (`?section=selection|quality|extraction`):

- **Study Selection**: two client-rendered charts fed by text endpoints,
  `articles_selection_chart` (per source: imported vs accepted) and
  `articles_per_year` (final selection by `year`), then the selection in
  numbers (a funnel of bars), the statuses per source, the criteria most used
  and the studies per year and status (`analytics.selection_summary`,
  `criteria_usage`, `studies_by_year`).
- **Quality Assessment** (`analytics.quality_overview`): the accepted studies
  assessed, partly or not yet, above and at most the cutoff; the scores of the
  fully assessed ones; the answers per question.
- **Data Extraction** (`analytics.extraction_choices`): the final selection
  done and to do; one chart per single choice, multiple choice or true/false
  field with the studies per option (text, number and date fields are left
  out).

K 6.5 data synthesis (descriptive tables, forest plots, qualitative
synthesis) is otherwise absent.

## 3. Reporting (K 7)

`/<u>/<r>/reporting/` opens on **Threats to Validity**
(`/<u>/<r>/reporting/threats/`, `reporting/threats.html`): each threat with
its type (free; Petersen et al. 2015 §3.6 and Wohlin et al. 2012 suggested),
name, description and mitigation, grouped by type (K 7 "strengths and
weaknesses"; P 5.1.5). The report has a *Threats to Validity* section.

**Manuscripts** (`/<u>/<r>/reporting/manuscripts/`,
`reporting/manuscripts.html`): the texts written from the review, any name,
each with its versions (every upload a new one; PDFs read in a viewer on the
page, other files downloaded).

Page `/<u>/<r>/reporting/export/` lets the user tick sections and
`download_docx` renders them (`reporting/export.py`). Content exists for
planning sections and for conducting search strings / import counts; the
"Quality Assessment", "Data Extraction" and "Data Analysis" sections are
headings only. K 7.2 (Table 9 report structure: background, review
questions, methods, included/excluded studies, results, discussion,
conclusions) is only partially covered. The PRISMA 2020 flow diagram (item 16a)
is on Data Analysis (Study Selection), built from the stage of the reviewers'
decisions, and downloads as SVG or PNG.

## 4. Where an AI agent would act (preview)

Every step above is a data operation on the review aggregate; none depends on
the browser. The API/CLI/MCP layer ([11-system-design.md](11-system-design.md))
exposes them so an agent can: draft the protocol from an objective; propose
keywords/synonyms and the search string; import search results; screen
titles/abstracts and record decisions **as its own user** (so the human can
review agreement); fill quality assessments and extraction forms; and read
analytics to draft the report. The engine that orchestrates this is out of
scope here; the data model additions it needs are listed in
[10-methodology.md](10-methodology.md) §4 and [12-roadmap.md](12-roadmap.md)
phase 8.
