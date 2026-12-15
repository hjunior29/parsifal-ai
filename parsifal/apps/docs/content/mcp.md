# MCP server

`parsifal-mcp` exposes this instance to agents through the
[Model Context Protocol](https://modelcontextprotocol.io/): one tool per API
operation (`parsifal_<operationId>`, for example `parsifal_articles_set_status`)
plus a few composite tools that save round-trips.

## Install and connect

```bash
pip install -e "clients/parsifal-cli[mcp]"
export PARSIFAL_URL=http://localhost:8000 PARSIFAL_TOKEN=pfl_...

# Claude Code (stdio)
claude mcp add parsifal -e PARSIFAL_URL=$PARSIFAL_URL -e PARSIFAL_TOKEN=$PARSIFAL_TOKEN -- parsifal-mcp

# Other stdio clients (Codex, Cursor, ...): command "parsifal-mcp" with the two environment variables.
# Remote agents: streamable HTTP
parsifal-mcp --transport http --host 0.0.0.0 --port 8765    # http://host:8765/mcp
```

`parsifal-mcp --url … --token … --profile …` override the environment, exactly
like the CLI. The server only talks to the API; it never touches the database.

## Tools

| Tool | Purpose |
|------|---------|
| `parsifal_reviews_list`, `parsifal_reviews_overview` | Find a review and see what exists / what is missing. |
| `parsifal_review_protocol` | The whole protocol as Markdown (also the resource `parsifal://reviews/{id}/protocol`). |
| `parsifal_articles_screen_batch` | A page of articles to screen (title, abstract, keywords) **with** the review's inclusion/exclusion criteria. |
| `parsifal_articles_set_status`, `parsifal_decisions_record` | Record selection decisions — consolidated, or as the agent's own independent decision. |
| `parsifal_article_quality_assess`, `parsifal_article_extraction_set`, `parsifal_article_extraction_evidence`, `parsifal_extraction_clear` | Quality answers, extracted values and their evidence; deleting the extracted data, keeping the fields. |
| `parsifal_snowballing_seeds`, `parsifal_snowballing_collections_import` | Snowballing: the seeds by iteration and their collections; import the BibTeX a person exported from a database with a seed's references or citations (never entries written by the agent). |
| `parsifal_workflow_guide` | The planning → conducting → reporting guide. |
| `parsifal_ai_screening_run` | Exclude with AI in one call: Jev rejects the studies that clearly meet an exclusion criterion; with `phase="inclusion"`, Include with AI: accepts those that meet the inclusion criteria (all, or one, as the protocol says) and never rejects; with `phase="screen"`, Screen with AI: both in one request, rejecting first. What is left out takes the settings of the last run of that action (`defaults=true`: Parsifal's); `criteria_ids` picks the criteria sent; continue with `run_id` if the time budget runs out. |
| `parsifal_ai_screening_impact`, `parsifal_ai_screening_rerun`, `parsifal_ai_screening_undo_preview`, `parsifal_ai_screening_undo` | What a run would rewrite before starting it; a new run with another's settings; what undoing the latest run would do, and undoing it (destructive): its decisions that still stand go back to the earlier ones and the statuses it set go back, unless changed since; the run before it becomes the latest. |
| `parsifal_library_access_get`, `parsifal_library_access_set`, `parsifal_library_access_delete` | Your library proxy (e.g. your institution's CAPES access): studies and sources then carry `access_url`, a link that opens them with that access in your browser. |
| `parsifal_export_*` | Save CSV/XLSX/JSON/DOCX files (`output_path`). |
| `parsifal_articles_pdf_upload`, `parsifal_articles_pdf_download`, `parsifal_articles_pdf_delete` | The study's PDF: upload a local file (`file` is its path), save it to `output_path`, or delete it. |

Tool annotations tell the client which tools are read-only, idempotent or
destructive, so it can ask you before deleting anything. `review_id` accepts a
numeric id or `author/slug`; lists are JSON arrays.

## Suggested first prompt

> Use the parsifal tools. Call `parsifal_workflow_guide` once, then
> `parsifal_reviews_overview` for review `alice/llm-assisted-slrs` and tell me
> what is missing in the protocol before we start screening.

See [Working with AI agents](/docs/agents/) for the recommended division of
work between the agent and the human reviewer.
