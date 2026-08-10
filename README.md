# DataHub Model Guardian

An agent that shifts ML governance left. It intercepts breaking schema changes in
CI/CD by asking the DataHub context graph a question a linter cannot answer:
**does any ML model actually depend on this column, and what does the column mean?**

A schema diff on its own is not a decision. `DROP COLUMN email` is harmless on a
staging table and a production incident on a table that feeds a live model. The
difference lives in metadata — lineage and glossary terms — which is exactly what
DataHub holds.

## What it actually does

1. **The pull request:** a data engineer drops the legacy `email` column from
   `fiction-retail.main.customers`.
2. **The webhook:** the CI/CD pipeline posts the schema diff to the agent.
3. **Lineage traversal:** the agent walks DataHub's lineage graph downstream,
   breadth-first, up to 4 hops. Tables are rarely wired straight to models; the
   real path is

   ```
   customers.email  --fineGrainedLineage-->  customer_ltv_features.email_domain
   customer_ltv_features  --Consumes-->  train_customer_ltv_model  --TrainedBy-->  customer_ltv_model
   ```

   so a single-hop lookup finds nothing.
4. **Column-level impact:** it reads the fine-grained lineage on each downstream
   dataset to name the individual **features** computed from the removed column,
   with their transforms — `customers.email` → `email_domain`,
   `SPLIT(email,'@')[1]`. Hop distance is not used to judge severity: a model is
   reported as *confirmed affected* when a feature it trains on is derived from
   the dropped column, however far away it sits. Models with no column-level
   link are reported separately as lower confidence.
5. **Semantic lookup:** it reads the glossary terms attached to the *removed
   column* (`EditableSchemaMetadata`), kept strictly separate from table-level
   terms — a term on the table says nothing about the column.
6. **Decision:** breaking + downstream models ⇒ **BLOCKED**. The agent writes a
   `MLGuardBlocked` tag back onto the dataset and raises a schema Assertion with
   a FAILURE run event, so the block is visible in DataHub's own Validation tab
   and not just in this UI. It proposes a deprecation patch instead of the drop.

The reasoning is **deterministic**, not an LLM. Schema comparison and graph
traversal are exact operations; a model that guesses at them adds risk without
adding information. The graph is the only source of truth, so if DataHub is
unreachable the agent returns **503 and refuses to rule** rather than emitting a
false "safe".

### Try breaking it

That is the point of the demo. In DataHub (http://localhost:9002), remove the
`PII` glossary term from `customers.email` and trigger the webhook again — the
governance paragraph disappears from the agent's report. Delete the ML models
and it stops blocking entirely and returns `ALLOWED`. Nothing about the verdict
is hardcoded.

## Setup

### Prerequisites
- Python 3.11+, Node.js, Docker Desktop

### 1. Start DataHub
```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
datahub docker quickstart
```
DataHub comes up at http://localhost:9002 (`datahub` / `datahub`).

### 2. Start the agent
```bash
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

### 3. Start the control center
```bash
cd frontend && npm install && npm run dev -- --port 5175
```

### 4. Seed the graph
Run the buttons in the Control Center header in order, or from the repo root:

```bash
datahub ingest -c fiction-retail/ingest.yaml   # schema for 10 tables
python fiction-retail/add_metadata.py          # descriptions + tags
python fiction-retail/add_lineage.py           # table-to-table lineage
python fiction-retail/add_ml_models.py         # feature tables, column lineage, models
python add_pii_term.py                         # PII term on customers.email
python -m ml.train                             # actually train customer_ltv_model
```

All paths are relative to the repository root — the ingest recipe resolves its
SQLite path from the working directory.

Then press **6. Trigger PR Webhook**.

## Expected results

| Change | Verdict |
|---|---|
| Drop `email` from `customers` | `BLOCKED` — kills feature `email_domain`; `customer_ltv_model` confirmed |
| Retype `email` to `INT` | `BLOCKED` — same feature breaks, quietly rather than loudly |
| Add a column to `customers` | `ALLOWED` — non-breaking |
| Drop `reason` from `returns` | `ALLOWED` — no downstream ML models |
| DataHub down | `503` — refuses to rule |

## It blocks a real pull request

[PR #1](https://github.com/minhtrix/datahub-model-guardian/pull/1) in this repo
is a live demonstration. It drops `customers.email` in a migration, and the
merge button is unavailable because Model Guardian posted a failing status:

```
model-guardian/schema — failure
Dropping email destroys feature(s) email_domain; breaks customer_ltv_model
```

`model-guardian/schema` is a required status check on `main`, so
`mergeStateStatus` is `BLOCKED` until the verdict changes. Approving the
override flips the same status to success — with the reason on it, so a green
check never misrepresents an accepted risk as "nothing was wrong":

```
model-guardian/schema — success
Override by minh: accepted risk, ML team migrating
```

Point the webhook at a commit by adding `repo` and `commit_sha`:

```bash
export GITHUB_TOKEN=$(gh auth token)   # needs the `repo` scope

curl -X POST http://localhost:8000/webhook/schema-change \
  -H 'Content-Type: application/json' \
  -d '{"dataset_urn":"urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)",
       "old_fields":[{"name":"customer_id","type":"VARCHAR"},{"name":"email","type":"VARCHAR"}],
       "new_fields":[{"name":"customer_id","type":"VARCHAR"}],
       "actor":"dataeng-alice",
       "repo":"you/your-repo","commit_sha":"<sha>"}'
```

**Why commit statuses and not check runs:** GitHub rejects check-run creation
from user tokens (`403 You must authenticate via a GitHub App`). Commit statuses
work with any repo-scoped token and block merges just as hard once required, so
this path is reproducible without installing an App. If `GITHUB_APP_TOKEN` is
set the gate switches to check runs automatically and renders the full report,
including the feature table, on the Checks tab.

## MCP server — ask the guard before you write the migration

The same guard is exposed over the Model Context Protocol, so an agent writing a
migration can check it *before* opening the pull request instead of finding out
in CI. Tools call `ModelGuardian` directly, so an agent and the CI webhook get
their verdict from the same code path.

```bash
python -m backend.mcp_server           # stdio
python -m backend.mcp_server --http    # streamable HTTP on :8765
```

Register it with Claude Code:

```bash
claude mcp add model-guardian -- python -m backend.mcp_server
```

Or in `claude_desktop_config.json` / `.mcp.json`:

```json
{
  "mcpServers": {
    "model-guardian": {
      "command": "python",
      "args": ["-m", "backend.mcp_server"],
      "cwd": "/path/to/this/repo",
      "env": { "DATAHUB_GMS": "http://localhost:8080" }
    }
  }
}
```

| Tool | Purpose |
|---|---|
| `guardian_check_schema_change` | Full before/after schema diff → verdict |
| `guardian_check_column_drop` | "What breaks if I drop these columns?" — reads the current schema from DataHub itself |
| `guardian_list_downstream_models` | ML blast radius of a table, with hop distance |

All three are read-only; nothing is written to DataHub. Ask Claude *"what breaks
if I drop the email column from customers?"* and it answers with the destroyed
feature, its transform, and the model that trains on it.

When DataHub is unreachable the tools return an error that explicitly says to
treat the result as *unknown*, never as safe.

## Example outputs

Captured from a running instance, in [`examples/`](examples/): blocked and
allowed verdicts, MCP tool responses, the model's measured metrics, and the
batch job failing after the change is merged.

## Tests

```bash
python -m pytest tests/ -q
```

54 tests, no DataHub required — the lineage graph and emitter are stubbed, so
the suite covers the decision logic: multi-hop traversal, direct vs indirect
models, cycle termination, refusing to rule on an unreachable graph, and
keeping column-level glossary terms separate from table-level ones, merging tags
instead of overwriting them, the MCP tool contract, and the GitHub gate
(including GitHub's 140-character status limit), and the feature contract.

## Architecture

- **MCP server:** `backend/mcp_server.py` — the guard as agent-callable tools
- **GitHub gate:** `backend/github_gate.py` — blocking commit status / check run
- **Agent API:** FastAPI + DataHub Python SDK (`DataHubGraph.scroll_lineage`,
  `get_aspect`, `DatahubRestEmitter`)
- **Control Center:** React + Vite. Renders the agent's live response — the panel
  has no hardcoded verdict, model list, or report text.
- **Catalog:** DataHub (Docker quickstart), v1.7.0

### Honest scope

- The **GitHub gate is real** — see PR #1. The panel inside the Control Center
  is still a mock rendering of that PR; the blocking status itself is posted to
  github.com.
- `customer_ltv_model` is **really trained** — see the ML pipeline section.
  `demand_forecast_model` is metadata only, kept so the guard has a second
  model to reason about with weaker evidence.
- The **dataset is synthetic** (`fiction-retail`, 10 tables).
- Everything read from and written to DataHub is real.

## 3D pitch demo

`http://localhost:5175/demo` — a React Three Fiber visualisation contrasting a
context-blind agent with one that reads the graph.

## Attribution — what is ours and what is not

The demo data and its two seeding scripts come from DataHub's own sample dataset
and are **not** our work:

| Not ours | Source |
|---|---|
| `fiction-retail/fiction-retail.db` (10 tables, ~680k rows) | [datahub-project/static-assets](https://github.com/datahub-project/static-assets/tree/main/datasets/fiction-retail) — originally [Kaggle, CC0](https://www.kaggle.com/datasets/nasalakshay/fiction-retail-e-commerce-dataset) |
| `fiction-retail/add_lineage.py` | same, reproduced with ASCII console output |
| `fiction-retail/add_metadata.py` | same, reproduced with ASCII console output |
| `fiction-retail/ingest.yaml` | same, with the SQLite path fixed for repo-root execution |

Everything the agent itself does is ours:

- `backend/guard.py` — lineage traversal, column-level impact resolution, schema
  invariants, the agent report, DataHub write-back
- `backend/app.py` — the CI/CD webhook and human-in-the-loop gate
- `backend/mcp_server.py` — the MCP tool surface
- `backend/github_gate.py` — the blocking commit status / check run
- `fiction-retail/add_ml_models.py` — feature tables with fine-grained lineage,
  training jobs, ML models. The upstream dataset has no ML layer at all; without
  this there is nothing downstream for a guard to protect.
- `add_pii_term.py` — the column-level PII glossary term
- `frontend/` — the Control Center
- `tests/` — 39 tests

## License

Apache 2.0
