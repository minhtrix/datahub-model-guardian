# Demo Video Script — 2:55

Hard limit 3:00. Record at 1080p. There is more material than time now, so the
cut list at the bottom matters: drop from the bottom up, never the last beat.

## Before recording

```bash
datahub docker quickstart

datahub ingest -c fiction-retail/ingest.yaml
python fiction-retail/add_metadata.py
python fiction-retail/add_lineage.py
python fiction-retail/add_ml_models.py
python add_pii_term.py

export GITHUB_TOKEN=$(gh auth token)
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
cd frontend && npm run dev -- --port 5175
```

Tabs to open in advance:
- **T1** Control Center — http://localhost:5175/
- **T2** PR #1 — https://github.com/minhtrix/datahub-model-guardian/pull/1
- **T3** DataHub lineage for `customers`
- **T4** DataHub schema view of `customers` (PII term on `email` visible)
- **T5** terminal, cleared

Reset before each take: re-run the webhook with `repo` + `commit_sha` so PR #1
is red again, and remove the `MLGuardApproved` tag if a previous take approved.

---

## 0:00 – 0:20 · The problem

> "This pull request drops a column called `email`. Every schema linter will
> approve it — the SQL is valid. Whether it's *safe* has nothing to do with the
> SQL. It depends on what consumes that column downstream, and what the column
> means. That's not in the diff. It's in the catalog."

**Screen:** T2, the PR diff — one line, `ALTER TABLE customers DROP COLUMN email`.

## 0:20 – 1:05 · Column-level impact — the core

> "Model Guardian receives the diff and walks DataHub's lineage. A table is
> never wired straight to a model: `customers` feeds a feature table, which
> feeds a training job, which trains the model.
>
> Most tools stop at 'something downstream is affected'. This reads DataHub's
> fine-grained lineage and names the casualty: the feature `email_domain`,
> computed as `SPLIT(email, '@')[1]`, stops being computable. That's the thing
> an ML engineer can act on.
>
> And it isn't guessing from graph distance — the model is three hops away. It's
> marked confirmed because a feature it trains on comes from the dropped column.
> Evidence, not proximity."

**Screen:** T1, press **6. Trigger PR Webhook**. Hold the "Features destroyed by
this change" table for ~4 seconds. Then T3 briefly to show the same path in
DataHub's own lineage view.

## 1:05 – 1:35 · It blocks the merge

> "This isn't a message in my own dashboard. The agent posts a failing status on
> the real commit. `model-guardian/schema` is a required check, so the merge
> button is gone — and the status says exactly why."

**Screen:** T2, reload. Show the red check reading *"Dropping email destroys
feature(s) email_domain; breaks customer_ltv_model"*, then scroll to the
disabled merge button.

## 1:35 – 2:05 · Ask before you write

> "The better place to catch this is before the pull request exists. The guard
> is also an MCP server, so the agent writing the migration can just ask."

**Screen:** T5, in Claude Code:

```
what breaks if I drop the email column from fiction-retail customers?
```

Show the answer naming `email_domain` and `customer_ltv_model`.

> "Same code path as CI. The agent and the pipeline cannot disagree."

## 2:05 – 2:35 · The human stays in charge

> "A guard that can't be overridden gets disabled. Approving the override swaps
> the tag in DataHub, closes the assertion, and releases the merge button — and
> the green check still says it was an override, not a clean bill of health."

**Screen:** T1, **Force Override**. Then T2 reload: green check reading
*"Override by minh: accepted risk, ML team migrating"*, merge button available.

## 2:35 – 2:55 · Prove it isn't scripted

> "None of this is hardcoded. Remove the PII term in DataHub, re-run, and the
> governance finding disappears — same code, different graph. And if DataHub is
> unreachable the agent returns 503 and refuses to rule, because approving a
> change on no evidence is the one thing a CI gate must never do."

**Screen:** T4, delete the PII term on `email`. Back to T1, trigger again, show
the report without the PII paragraph.

---

## Cut list, in order

1. The DataHub lineage view at 1:05 (T3) — nice, not load-bearing
2. The 3D pitch demo — do not show it at all unless you finish early
3. The override beat (2:05) — painful to lose, but the block matters more
4. Never cut 2:35. If the reasoning looks scripted, nothing else counts.

## Notes

- Don't say "AI analysis". The reasoning is deterministic and that is a feature
  in a CI gate. Say "the agent reads the graph and decides".
- Say "confirmed by column-level lineage", not "probably affected".
- If a button click seems not to register in the Control Center, click again —
  don't narrate it.
