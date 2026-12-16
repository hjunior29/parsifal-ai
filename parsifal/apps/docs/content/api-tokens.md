# API keys

Scripts, the command-line client and AI agents (Claude Code, Codex, …)
authenticate to the JSON API with an **API key**. Every key works on **all your
reviews**: it can create, change and delete reviews and everything in them,
and use your library. Keys are created and managed only here, in the browser:
**a key cannot create keys or agents**.

## Who uses the key: an agent or yourself

When you create a key you choose who it is for:

- **A new AI agent**: give it a name (for example *Claude* or *Codex*).
  Parsifal creates an account of its own for it (`agent-claude`, without a
  password) that belongs to you and works in your name on all your reviews.
  Everything it does is recorded as the agent's, so its screening decisions
  are those of one more reviewer and can be compared with yours (see
  [Multiple reviewers](/docs/multi-reviewer/)). Give each AI its own agent;
  for two independent AI reviewers, create two agents.
- **One more key of an existing agent**: the same agent on another machine
  (laptop and server, for example).
- **Myself**: the key acts as you, and what it does is recorded as yours.

A review an agent creates is yours (you are its main author); its history
says the agent created it.

## Creating a key

1. Open **Settings → API keys**.
2. Choose who uses it, name the key after where it is used (for example
   *"Claude Code on my laptop"*) and click **Create key**.
3. Copy the key (`pfl_…`). It is shown **once**: only a hash is stored. If you
   lose it, revoke it and create another one.

Administrators can also create keys that act as a user from the server:

```bash
python manage.py create_api_token --user alice --name "research assistant"
```

and `python manage.py init --token NAME` prints one for the administrator at
setup time.

## Using a key

```bash
export PARSIFAL_URL=http://localhost:8000
export PARSIFAL_TOKEN=pfl_...
curl -H "Authorization: Bearer $PARSIFAL_TOKEN" $PARSIFAL_URL/api/v1/me
```

`/me` says whether the key is an agent's (`agent_name`) and whom it acts for
(`acts_for`). The [CLI](/docs/cli/) and the [MCP server](/docs/mcp/) read the
same two environment variables (or a saved profile).

## Managing keys and agents

Everything below is in **Settings → API keys**; the API, CLI and MCP only
list (`GET /api/v1/tokens`: the keys of the account in use; `GET
/api/v1/agents`, `parsifal agent list`: your agents and what each recorded).

- **Revoke** a key: it stops working at once and stays listed; then
  **Delete** removes it from the list.
- **Deactivate** an agent: all its keys are revoked and its account is
  locked; everything it recorded stays. **Activate** it again and give it a
  new key to use it once more.
- **Delete** an agent: permanent. It deletes the account, its keys and
  everything recorded under it **in every review** (screening decisions,
  quality assessments, extracted data); studies it imported stay, without an
  author. The confirmation shows what it recorded in each review.

## Recommendations

- One agent per AI, one key per machine, so revoking one does not break the
  others.
- Treat keys like passwords: environment variables or the CLI's config file
  (`~/.config/parsifal/config.toml`, created with mode 600), never in
  repositories or chat transcripts.
