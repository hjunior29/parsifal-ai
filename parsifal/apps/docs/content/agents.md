# Working with AI agents

Parsifal does not run language models itself. It gives agents (Claude Code,
Codex, custom scripts) the same operations a human has, through the
[API](/docs/api/), the [CLI](/docs/cli/) and the [MCP server](/docs/mcp/), and it
records **who** did what, so the human author stays accountable for the review.

## Set-up that keeps you in control

1. Create the agent in **Settings → API keys**: choose *A new AI agent*, name
   it (*Claude*, *Codex*) and copy its key, shown **once**. The agent is an
   account of its own (`agent-claude`) that belongs to you and works in your
   name on **all your reviews**: it can create, change and delete reviews and
   everything in them. Everything it writes is attributed to it, and its
   screening decisions count as one more reviewer. See [API keys](/docs/api-tokens/).
2. Stay in control from the browser: only there are keys and agents created,
   deactivated (keys revoked, records kept) or deleted (permanent: the
   account, its keys and everything recorded under it in every review). A
   key cannot create keys or agents.
3. Prefer **independent decisions** over direct status changes during
   screening (next section), so the agent's judgement can be measured before
   it affects the selection.

## What an agent can do at each phase

| Phase | Typical agent tasks | Tools / commands |
|-------|---------------------|------------------|
| Planning | Draft objective and PICOC from your research idea; propose research questions, keywords and synonyms; generate and refine the search string; suggest inclusion/exclusion criteria, a quality checklist and extraction fields | `reviews_update`, `questions_create`, `keywords_create`, `search_string_generate`, `criteria_create`, `quality_questions_create`, `extraction_fields_create` |
| Search | Document each source search (type, date, years, results); import BibTeX exports; detect duplicates | `source_search_update`, `articles_import`, `articles_duplicates`, `articles_resolve_duplicates` |
| Selection | Screen titles and abstracts against the criteria, in batches, recording a decision and the criterion as reason | `articles_screen_batch`, `decisions_record` (recommended) or `articles_set_status` |
| Quality assessment | Read the study's PDF when it has one; answer the checklist per accepted study, with notes | `articles_pdf_download`, `article_quality_assess` |
| Extraction | Fill extraction fields, each value with its evidence (the passage, page, figure or table of the study that supports it: a study is done only when every value has one); a study is classified with the choice fields of the form | `article_extraction_set` (`evidence`), `article_extraction_evidence` |
| Reporting | Read analytics and exports, draft the report text around them | `analytics_*`, `export_*`, `reviews_overview` |

## Screening with independent decisions

1. The agent records its decisions with `decisions_record` (stage
   `title_abstract` first, `full_text` later), always with a criterion id as
   the reason and a short comment.
2. You record yours — in the UI (study selection sets the consolidated status)
   or also as decisions (`parsifal decision record …`).
3. Compare: `decisions_agreement` gives percent agreement and Cohen's kappa;
   `decisions_disagreements` lists the studies to discuss.
4. Consolidate: `decisions_consolidate` with the rule you decided in the
   protocol — `unanimous`, `any_include` (a study passes to the next stage if
   any reviewer includes it) or `majority` — and resolve the rest by hand.

Record the rule and the kappa in the protocol (`selection_procedure`) and in
the report; both guidelines ask for it.

## Guard-rails

- Agents only act within the reviews of the person they belong to; any other
  review does not exist for them (`404`).
- Destructive operations are marked as such for MCP clients; the CLI asks for
  confirmation on a terminal.
- Review the agent's reasons (`comments`, `selection_criteria`) rather than
  only its counts; the *Decisions* summary in `reviews_overview` shows how
  many studies each reviewer decided at each stage.
- Nothing leaves your instance, except with *Exclude/Include/Screen with AI*, which sends
  what the run's request says about each study (by default its title, keywords
  and abstract) to Jev (TypeSafe) with the caller's key. Otherwise the agent reads abstracts (and the PDFs you uploaded) from your
  instance and writes decisions back to it. PDFs stay in the data directory, or
  in your own bucket when the instance is configured with one.
