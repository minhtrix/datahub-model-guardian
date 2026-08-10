# Example outputs

Real output captured from a running instance — nothing here is hand-written.
Reproduce with the setup in the [root README](../README.md).

| File | What it shows |
|---|---|
| [`verdict-blocked-drop-email.json`](verdict-blocked-drop-email.json) | Dropping `customers.email`. Names the destroyed feature, its transform, its **measured** importance, the model that consumes it, and the PII term on the column. |
| [`verdict-allowed-add-column.json`](verdict-allowed-add-column.json) | Adding a column. Non-breaking, so the guard allows it. |
| [`verdict-allowed-no-ml-downstream.json`](verdict-allowed-no-ml-downstream.json) | Dropping a column from `returns`, which no model depends on. Allowed — the guard does not block on principle, only on evidence. |
| [`mcp-check-column-drop.json`](mcp-check-column-drop.json) | The same question asked through the MCP server, as an agent would before writing the migration. |
| [`mcp-list-downstream-models.json`](mcp-list-downstream-models.json) | ML blast radius of a table, with hop distance. |
| [`model-training-metrics.json`](model-training-metrics.json) | Measured metrics and permutation importances from `python -m ml.train`. These are what the guard reads back out of DataHub. |
| [`inference-failure-after-drop.txt`](inference-failure-after-drop.txt) | The batch scoring job after the pull request is merged. It produces no predictions. |

## The point of the last two together

`model-training-metrics.json` shows `email_domain` at an importance of
**-0.0018** — the model gets no signal from it. So dropping the column costs no
accuracy at all.

`inference-failure-after-drop.txt` shows the job dying anyway, because the
feature pipeline reads the column directly.

That distinction is what the agent reports, and why it recommends removing the
feature in the same change rather than simply refusing the migration. A guard
that blocks everything gets switched off.
