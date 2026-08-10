import { useState } from 'react'
import './index.css'

const API = 'http://localhost:8000'
const DATASET_URN =
  'urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)'

// The commit this demo rules on. Sending these makes the verdict land on the
// real pull request as a commit status, so the button press and the blocked
// merge button are one causal chain rather than two things that look related.
// Leave PR_REPO empty to run the agent without touching GitHub.
const PR_REPO = import.meta.env.VITE_PR_REPO ?? 'minhtrix/datahub-model-guardian'
const PR_COMMIT_SHA =
  import.meta.env.VITE_PR_SHA ?? '3036199265c9f65364b14839ffd7e0052ca38491'

const githubTarget = () =>
  PR_REPO ? { repo: PR_REPO, commit_sha: PR_COMMIT_SHA } : {}

// The pull request the demo simulates: dataeng drops the legacy `email` column.
const PR_OLD_FIELDS = [
  { name: 'customer_id', type: 'VARCHAR' },
  { name: 'email', type: 'VARCHAR' },
  { name: 'signup_date', type: 'DATE' },
]
const PR_NEW_FIELDS = [
  { name: 'customer_id', type: 'VARCHAR' },
  { name: 'signup_date', type: 'DATE' },
]

type ImpactedFeature = {
  source_column: string
  feature: string
  feature_dataset: string
  transform: string
  /** Permutation importance measured during training, read back from DataHub.
   *  Absent when the model has published no metrics for this feature. */
  importance?: number
}

type AgentAnalysis = {
  ai_report: string
  fix_suggestion: string
  sql_patch: string
  semantic_context: string
  glossary_terms: string[]
  field_terms_by_column: Record<string, string[]>
  dataset_terms: string[]
  impacted_features: ImpactedFeature[]
}

type GuardResponse = {
  status: 'BLOCKED' | 'ALLOWED'
  reason?: string
  dataset?: string
  violations?: string[]
  missing_columns?: string[]
  impacted_model_names?: string[]
  direct_model_names?: string[]
  impacted_features?: ImpactedFeature[]
  agent?: AgentAnalysis
}

const shortName = (urn: string) => urn.split(',').slice(-2)[0] ?? urn

export default function Dashboard() {
  const [report, setReport] = useState<GuardResponse | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [overridden, setOverridden] = useState(false)
  const [fixApplied, setFixApplied] = useState(false)
  const [log, setLog] = useState<string[]>([])

  const note = (m: string) =>
    setLog((prev) => [`${new Date().toLocaleTimeString()}  ${m}`, ...prev].slice(0, 8))

  const blocked = report?.status === 'BLOCKED'
  const agent = report?.agent

  const runScript = async (scriptName: string, args: string[] = []) => {
    setBusy(true)
    setError(null)
    note(`running ${scriptName} ${args.join(' ')}`)
    try {
      const res = await fetch(`${API}/api/run-script`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ script_name: scriptName, args }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail ?? 'script failed')
      note(`${scriptName} finished`)
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setError(`${scriptName}: ${msg}`)
      note(`${scriptName} FAILED`)
    } finally {
      setBusy(false)
    }
  }

  const triggerWebhook = async () => {
    setBusy(true)
    setError(null)
    setOverridden(false)
    setFixApplied(false)
    note('POST /webhook/schema-change')
    try {
      const res = await fetch(`${API}/webhook/schema-change`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          dataset_urn: DATASET_URN,
          old_fields: PR_OLD_FIELDS,
          new_fields: PR_NEW_FIELDS,
          actor: 'dataeng-alice',
          ...githubTarget(),
        }),
      })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail ?? `HTTP ${res.status}`)
      setReport(data)
      note(`agent responded: ${data.status}`)
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setReport(null)
      setError(`Agent unreachable or refused to rule: ${msg}`)
      note('webhook FAILED')
    } finally {
      setBusy(false)
    }
  }

  const handleOverride = async () => {
    setBusy(true)
    try {
      const res = await fetch(`${API}/gate/approve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          dataset_urn: report?.dataset ?? DATASET_URN,
          approver: 'admin_user',
          reason: 'Manual override via Control Room',
          ...githubTarget(),
        }),
      })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      setOverridden(true)
      note('human override written to DataHub')
    } catch (e) {
      setError(`Override failed: ${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="terminal-container">
      <header
        className="header"
        style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}
      >
        <div className="header-title">
          MODEL GUARDIAN <span>//</span> CONTROL CENTER
        </div>

        <div style={{ display: 'flex', gap: '10px' }}>
          <button
            className="btn btn-primary"
            disabled={busy}
            onClick={() => runScript('datahub', ['ingest', '-c', 'fiction-retail/ingest.yaml'])}
          >
            1. Seed Schema
          </button>
          <button
            className="btn btn-primary"
            disabled={busy}
            onClick={() => runScript('fiction-retail/add_metadata.py')}
          >
            2. Metadata
          </button>
          <button
            className="btn btn-primary"
            disabled={busy}
            onClick={() => runScript('fiction-retail/add_lineage.py')}
          >
            3. Lineage
          </button>
          <button
            className="btn btn-primary"
            disabled={busy}
            onClick={() => runScript('fiction-retail/add_ml_models.py')}
          >
            4. ML Models
          </button>
          <button
            className="btn btn-alert"
            disabled={busy}
            onClick={() => runScript('add_pii_term.py')}
          >
            5. Inject PII Term
          </button>
          <button className="btn btn-alert" disabled={busy} onClick={triggerWebhook}>
            6. Trigger PR Webhook
          </button>
        </div>

        <div className="api-status">
          <div className={`status-dot ${error ? 'offline' : ''}`}></div>
          {busy ? 'WORKING...' : error ? 'ERROR' : 'AGENT READY'}
        </div>
      </header>

      <div className="app-container">
        <main className="dashboard">
          <section className="feed-panel glass">
            <div className="panel-header">Incident Feed</div>
            <div className="feed-content">
              {error && (
                <div className="alert-card">
                  <div className="alert-header">
                    <span className="alert-badge">ERROR</span>
                  </div>
                  <div className="alert-title">Agent could not rule on this change</div>
                  <div className="alert-meta">{error}</div>
                </div>
              )}

              {!report && !error && (
                <div className="alert-card">
                  <div className="alert-title">No decision yet</div>
                  <div className="alert-meta">
                    Seed the graph (1-5), then trigger the PR webhook (6).
                  </div>
                </div>
              )}

              {report && (
                <div className="alert-card">
                  <div className="alert-header">
                    <span className="alert-badge">{blocked ? 'CRITICAL' : 'CLEARED'}</span>
                  </div>
                  <div className="alert-title">
                    {blocked ? 'Schema Mutation Blocked' : 'Schema Change Allowed'}
                  </div>
                  <div className="alert-meta">
                    TARGET: {shortName(report.dataset ?? DATASET_URN)}
                  </div>
                  {blocked ? (
                    <div className="alert-meta" style={{ color: 'var(--accent)' }}>
                      REASON: removed {report.missing_columns?.join(', ')}
                    </div>
                  ) : (
                    <div className="alert-meta">{report.reason}</div>
                  )}
                </div>
              )}

              {log.map((l, i) => (
                <div key={i} className="alert-meta" style={{ fontSize: '11px', padding: '2px 0' }}>
                  {l}
                </div>
              ))}
            </div>
          </section>

          <section className="decision-panel glass">
            <div className="panel-header">Decision Context</div>
            <div className="decision-content">
              <div className="section-title">DataHub Lineage Trace</div>
              {report?.impacted_model_names?.length ? (
                <div className="trace-graph">
                  <div className="node">
                    <span className="node-type">DATASET</span>
                    <span>{shortName(report.dataset ?? DATASET_URN)}</span>
                  </div>
                  <div className={`connector ${blocked ? 'blocked' : ''}`}></div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                    {report.impacted_model_names.map((m) => {
                      const isDirect = report.direct_model_names?.includes(m)
                      return (
                        <div key={m} className={`node ${blocked && isDirect ? 'critical' : ''}`}>
                          <span className="node-type">ML MODEL</span>
                          <span>{m}</span>
                          <span className="alert-meta" style={{ fontSize: '10px' }}>
                            {isDirect
                              ? 'confirmed via column-level lineage'
                              : 'downstream, no column-level link'}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                </div>
              ) : (
                <div className="alert-meta">
                  {report
                    ? 'No downstream ML models resolved from the graph.'
                    : 'Awaiting a decision.'}
                </div>
              )}

              {agent && (
                <>
                  <div className="section-title">Glossary Terms (live from DataHub)</div>
                  <div className="alert-meta">
                    {Object.keys(agent.field_terms_by_column).length
                      ? Object.entries(agent.field_terms_by_column).map(([col, terms]) => (
                          <div key={col}>
                            <code>{col}</code> &rarr; {terms.join(', ')}
                          </div>
                        ))
                      : 'No glossary terms on the removed column(s).'}
                  </div>

                  <div className="section-title">Features Destroyed by This Change</div>
                  {agent.impacted_features?.length ? (
                    <table className="diff-table" style={{ width: '100%' }}>
                      <thead>
                        <tr>
                          <th>Column</th>
                          <th>Feature</th>
                          <th>Transform</th>
                          <th>Measured importance</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(agent.impacted_features ?? []).map((f, i) => (
                          <tr key={i}>
                            <td>
                              <code>{f.source_column}</code>
                            </td>
                            <td>
                              <code>{f.feature}</code>
                            </td>
                            <td style={{ fontSize: '11px' }}>{f.transform}</td>
                            <td style={{ fontSize: '11px' }}>
                              {typeof f.importance === 'number' ? (
                                <span
                                  style={{
                                    color:
                                      f.importance >= 0.01 ? 'var(--accent)' : 'inherit',
                                  }}
                                >
                                  {f.importance >= 0 ? '+' : ''}
                                  {f.importance.toFixed(4)}
                                  {f.importance < 0.01 && ' (no signal)'}
                                </span>
                              ) : (
                                'not measured'
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <div className="alert-meta">
                      No column-level lineage recorded for the removed column(s).
                    </div>
                  )}

                  <div className="section-title">Agent Impact Analysis</div>
                  <div className="ai-typewriter">{agent.ai_report}</div>

                  <div className="action-bar" style={{ marginTop: '24px' }}>
                    <button
                      className={`btn ${overridden ? 'btn-success' : 'btn-alert'}`}
                      onClick={handleOverride}
                      disabled={!blocked || overridden || busy}
                    >
                      {overridden ? 'OVERRIDE APPLIED' : 'FORCE OVERRIDE (ACCEPT RISK)'}
                    </button>
                  </div>
                </>
              )}
            </div>
          </section>
        </main>

        <aside className="github-panel">
          <div className="github-header" style={{ display: 'flex', justifyContent: 'space-between' }}>
            <div>
              <div className="github-title">Drop legacy columns #42</div>
              <div className="github-meta">dataeng-alice wants to merge 1 commit into main</div>
            </div>
            <span
              style={{
                backgroundColor: '#ffaa00',
                color: '#000',
                padding: '4px 8px',
                fontSize: '10px',
                borderRadius: '4px',
                fontWeight: 'bold',
              }}
            >
              SIMULATED GITHUB VIEW
            </span>
          </div>

          <div className="github-comment">
            <div className="github-avatar">MG</div>
            <div className="github-comment-box">
              <div className="github-comment-header">
                <strong>Model Guardian (bot)</strong>
              </div>
              <div className="github-comment-body">
                {!report && <p>Waiting for the CI/CD webhook.</p>}

                {report && !blocked && <p>No downstream ML impact found. Safe to merge.</p>}

                {report && blocked && agent && (
                  <>
                    <p>
                      <strong>CI/CD Blocked: Breaking Schema Change Detected</strong>
                    </p>
                    <ul>
                      {report.violations?.map((v, i) => (
                        <li key={i}>{v}</li>
                      ))}
                    </ul>
                    <p>
                      <strong>Agent Suggestion:</strong>
                      <br />
                      {agent.fix_suggestion}
                    </p>
                    <div className="github-code-block">
                      <pre style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{agent.sql_patch}</pre>
                    </div>
                    <button
                      className="btn-github"
                      onClick={() => setFixApplied(true)}
                      disabled={fixApplied}
                    >
                      {fixApplied ? 'Fix staged' : 'Commit Suggestion'}
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>
        </aside>
      </div>
    </div>
  )
}
