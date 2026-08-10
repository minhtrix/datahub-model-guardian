# Demo Video Script — 2:50

Target: under 3:00 (hard limit). Record 1280x720 or 1080p. Keep the DataHub UI,
the Control Center and a terminal open on separate tabs before you hit record.

## Before recording

```bash
# 1. DataHub up
datahub docker quickstart

# 2. Seed everything from the repo root
datahub ingest -c fiction-retail/ingest.yaml
python fiction-retail/add_metadata.py
python fiction-retail/add_lineage.py
python fiction-retail/add_ml_models.py
python add_pii_term.py

# 3. Agent
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000

# 4. UI
cd frontend && npm run dev -- --port 5175
```

Open these tabs in advance:
- **T1** Control Center — http://localhost:5175/
- **T2** DataHub lineage for `customers` — http://localhost:9002
- **T3** DataHub schema view of `customers`, `email` field (PII term visible)
- **T4** terminal, cleared

Reset before each take: the dataset keeps the `MLGuardBlocked` tag from the last
run. Remove it in DataHub, or just don't show the tag panel until the block.

---

## 0:00 – 0:25 · The problem

> "This is a pull request that drops a legacy column called `email`. Every
> schema linter in existence will approve it — the SQL is valid.
>
> But whether this change is safe has nothing to do with the SQL. It depends on
> who consumes that column downstream, and what the column *means*. That
> information isn't in the diff. It's in the catalog."

**Screen:** T1, the GitHub panel on the right showing PR #42.

## 0:25 – 0:50 · What the agent is asked

> "Model Guardian sits in CI. It receives the schema diff and asks DataHub two
> questions: does any ML model depend on this table, and does this column carry
> a governance classification?"

**Screen:** T4, show the actual request:

```bash
curl -X POST http://localhost:8000/webhook/schema-change \
  -H 'Content-Type: application/json' \
  -d '{"dataset_urn":"urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)",
       "old_fields":[{"name":"customer_id","type":"VARCHAR"},{"name":"email","type":"VARCHAR"}],
       "new_fields":[{"name":"customer_id","type":"VARCHAR"}],
       "actor":"dataeng-alice"}'
```

## 0:50 – 1:30 · The traversal (the core)

> "A table is almost never wired directly to a model. The real path runs through
> a training job: the dataset is *consumed by* `train_customer_ltv_model`, which
> *trains* `customer_ltv_model`. A one-hop lookup finds nothing, so the agent
> walks the graph breadth-first.
>
> It separates what it found. `customer_ltv_model` trains directly on this
> table. `demand_forecast_model` is only reachable through `orders`, so it's
> reported as indirect and lower confidence — the agent doesn't overstate what
> the graph told it."

**Screen:** T2, DataHub's own lineage view — trace `customers` → job → model with
the cursor. Then cut to T1 showing the two model nodes with their labels.

## 1:30 – 2:05 · Column-level impact (the strongest beat)

> "Here's what makes this actionable. Most tools stop at 'a model downstream is
> affected'. Model Guardian reads DataHub's fine-grained lineage and names the
> feature: `email_domain`, computed as `SPLIT(email, '@')[1]`, stops being
> computable. That's what an ML engineer needs to know.
>
> And it doesn't guess from graph distance — the model is three hops away
> through a feature table. It's marked confirmed because a feature it trains on
> is derived from the dropped column. Evidence, not proximity.
>
> The column also carries the glossary term `PII`, so this stops being a
> migration and becomes a governance review."

**Screen:** T1, the "Features destroyed by this change" table, then the Glossary
Terms panel (`email → PII`), then the Agent Impact Analysis. Hold the feature
table for ~4 seconds — it's the shot people will remember.

## 2:00 – 2:30 · It writes back

> "The block isn't just a message in my own UI. The agent tags the dataset
> `MLGuardBlocked` and raises a schema Assertion with a failed run event — so
> the block shows up in DataHub's Validation tab for anyone who looks at this
> table, and it proposes a deprecation instead of the drop."

**Screen:** T2 → reload the dataset page, show the tag, then the Validation tab
with the failed assertion. Cut back to T1's SQL patch.

## 2:30 – 2:50 · Prove it isn't scripted

> "None of this is hardcoded. If I remove the PII term in DataHub and re-run,
> the governance finding disappears — same code, different graph. And if DataHub
> is unreachable, the agent returns 503 and refuses to rule, because approving a
> change on no evidence is the one failure mode you can't have in CI."

**Screen:** T3, delete the PII term on `email`. Back to T1, press **6. Trigger PR
Webhook**. Show the report without the PII paragraph.

---

## Notes

- The single most convincing beat is the last one. If you're running long, cut
  the 3D demo and the write-back detail, never this.
- Don't say "AI analysis" — the reasoning is deterministic and that's a strength
  in a CI gate. Say "the agent reads the graph and decides".
- Don't show the `/demo` 3D scene unless you have spare seconds; it's a pitch
  visual, not evidence.
