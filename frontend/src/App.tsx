import { useState } from 'react'
import './index.css'

function App() {
  const [status, setStatus] = useState('BLOCKED')
  const [onboardingStep, setOnboardingStep] = useState(0) // Set to 0 to bypass onboarding for now
  
  // Simulated Agent Analysis Data
  const aiReport = "Agent Analysis: The removed column 'email' is mapped to Glossary Term 'PII' and is used as the primary join-key for downstream ML Model 'customer_ltv_model'. Dropping this column will cause a 100% data drift and fail the daily batch inference."
  const fixSuggestion = "Instead of dropping 'email', deprecate it first to allow the ML team to migrate."
  const sqlPatch = "ALTER TABLE customers ADD COLUMN email VARCHAR(255) /* RESTORED BY AGENT */;\nCOMMENT ON COLUMN customers.email IS 'DEPRECATED: Pending ML migration';"

  const handleOverride = async () => {
    try {
      const res = await fetch('http://localhost:8000/gate/approve', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          dataset_urn: 'urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.customers,PROD)',
          approver: 'admin_user',
          reason: 'Manual override via Stitch Control Room'
        })
      });
      
      if (res.ok) {
        setStatus('APPROVED')
      } else {
        alert('Failed to override')
      }
    } catch (e) {
      console.warn('Backend not reachable. Simulating override.')
      setStatus('APPROVED')
    }
  }

  const handleApplyFix = () => {
    alert("Agent Fix Applied! SQL Patch sent to CI/CD pipeline.");
    setStatus('FIXED');
  }

  return (
    <div className="terminal-container">
      <header className="header">
        <div className="header-title">MODEL GUARDIAN <span>//</span> CONTROL CENTER</div>
        <div className="api-status">
          <div className="status-dot"></div>
          DATAHUB GMS: CONNECTED
        </div>
      </header>

      <div className="app-container">
        {/* Left Column: DataHub Control Room */}
        <main className="dashboard">
          <section className="feed-panel glass">
            <div className="panel-header">Incident Feed</div>
            <div className="feed-content">
              <div className="alert-card">
                <div className="alert-header">
                  <span className="alert-badge">{status === 'FIXED' ? 'RESOLVED' : 'CRITICAL'}</span>
                  <span className="alert-meta">10:42 AM</span>
                </div>
                <div className="alert-title">Schema Mutation Blocked</div>
                <div className="alert-meta">TARGET: fiction-retail.customers</div>
                <div className="alert-meta" style={{color: 'var(--accent)'}}>REASON: Missing 'email' column</div>
              </div>
            </div>
          </section>

          <section className="decision-panel glass">
            <div className="panel-header">Decision Context</div>
            <div className="decision-content">
              
              <div className="section-title">DataHub Lineage Trace</div>
              <div className="trace-graph">
                <div className="node">
                  <span className="node-type">DATASET</span>
                  <span>fiction-retail.customers</span>
                  <span className="alert-meta" style={{fontSize: '10px'}}>Owner: DataEng Team</span>
                </div>
                <div className={`connector ${status === 'BLOCKED' ? 'blocked' : ''}`}></div>
                <div className={`node ${status === 'BLOCKED' ? 'critical' : ''}`}>
                  <span className="node-type">ML MODEL</span>
                  <span>customer_ltv_model</span>
                  <span className="alert-meta" style={{fontSize: '10px'}}>Owner: ML Team</span>
                </div>
              </div>

              <div className="section-title">AI Impact Analysis</div>
              <div className="ai-typewriter">
                {aiReport}
              </div>

              <div className="action-bar" style={{marginTop: '24px'}}>
                <button 
                  className={`btn ${status === 'APPROVED' ? 'btn-success' : 'btn-alert'}`} 
                  onClick={handleOverride}
                  disabled={status !== 'BLOCKED'}
                >
                  {status === 'APPROVED' ? '✓ OVERRIDE APPLIED' : 'FORCE OVERRIDE (ACCEPT RISK)'}
                </button>
              </div>

            </div>
          </section>
        </main>

        {/* Right Column: GitHub Developer View */}
        <aside className="github-panel">
          <div className="github-header">
            <svg height="24" aria-hidden="true" viewBox="0 0 16 16" version="1.1" width="24" fill="#c9d1d9"><path d="M8 0c4.42 0 8 3.58 8 8a8.013 8.013 0 0 1-5.45 7.59c-.4.08-.55-.17-.55-.38 0-.27.01-1.13.01-2.2 0-.75-.25-1.23-.54-1.48 1.78-.2 3.65-.88 3.65-3.95 0-.88-.31-1.59-.82-2.15.08-.2.36-1.02-.08-2.12 0 0-.67-.22-2.2.82-.64-.18-1.32-.27-2-.27-.68 0-1.36.09-2 .27-1.53-1.03-2.2-.82-2.2-.82-.44 1.1-.16 1.92-.08 2.12-.51.56-.82 1.28-.82 2.15 0 3.06 1.86 3.75 3.64 3.95-.23.2-.44.55-.51 1.07-.46.21-1.61.55-2.33-.66-.15-.24-.6-.83-1.23-.82-.67.01-.27.38.01.53.34.19.73.9.82 1.13.16.45.68 1.31 2.69.94 0 .67.01 1.3.01 1.49 0 .21-.15.45-.55.38A7.995 7.995 0 0 1 0 8c0-4.42 3.58-8 8-8Z"></path></svg>
            <div>
              <div className="github-title">Drop legacy columns #42</div>
              <div className="github-meta">dataeng-alice wants to merge 1 commit into main</div>
            </div>
          </div>
          
          <div className="github-comment">
            <div className="github-avatar">MG</div>
            <div className="github-comment-box">
              <div className="github-comment-header">
                <strong>Model Guardian (bot)</strong> commented 2 minutes ago
              </div>
              <div className="github-comment-body">
                <p>❌ <strong>CI/CD Blocked: Breaking Schema Change Detected</strong></p>
                <p>DataHub Lineage reveals that dropping <code>email</code> breaks downstream AI applications.</p>
                
                <p><strong>Agent Suggestion:</strong><br/>{fixSuggestion}</p>
                
                <div className="github-code-block">
                  {sqlPatch}
                </div>
                
                <button 
                  className="btn-github" 
                  onClick={handleApplyFix}
                  disabled={status === 'FIXED'}
                >
                  {status === 'FIXED' ? '✓ Fix Applied' : 'Commit Suggestion'}
                </button>
              </div>
            </div>
          </div>
        </aside>
      </div>
    </div>
  )
}

export default App
