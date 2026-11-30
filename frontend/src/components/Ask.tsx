import '../styles/Ask.css'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { api, type AskResult } from '../api'
import { useAuth } from '../auth'

const CONDITIONS = [
  { value: 'A', label: 'A: schema only' },
  { value: 'B', label: 'B: schema + 3 sample rows per table' },
  { value: 'C', label: 'C: schema + 5 example questions' },
]

function cell(value: unknown) {
  if (value === null || value === undefined) return ''
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

function Ask() {
  const { user, loading } = useAuth()
  const [question, setQuestion] = useState('')
  const [condition, setCondition] = useState('C')
  const [result, setResult] = useState<AskResult | null>(null)
  const [error, setError] = useState('')
  const [asking, setAsking] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setAsking(true)
    setError('')
    setResult(null)
    try {
      setResult(await api<AskResult>('/api/ask', { method: 'POST', body: JSON.stringify({ question, condition }) }))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setAsking(false)
    }
  }

  if (loading) {
    return <main className="content-page"><p className="loading">Checking your account…</p></main>
  }

  return (
    <main className="content-page ask-page">
      <div className="page-intro">
        <h1>Ask Hokie Rec.</h1>
        <p>Ask a question about leagues, teams and games in plain English. An AI model writes the SQL, and Hokie Rec runs it read-only.</p>
      </div>
      {!user ? (
        <section className="empty-state">
          <h2>Sign in to continue</h2>
          <p>Ask is available to signed-in users.</p>
          <Link className="button button-primary" to="/sign-in?next=/ask">Sign in</Link>
        </section>
      ) : (
        <>
          <form className="form-stack ask-form" onSubmit={submit}>
            <label className="field">Question
              <textarea value={question} onChange={e => setQuestion(e.target.value)} maxLength={500} rows={3} required
                placeholder="Which teams in fall basketball haven't lost a game?" />
            </label>
            <label className="field">Prompt
              <select value={condition} onChange={e => setCondition(e.target.value)}>
                {CONDITIONS.map(c => <option key={c.value} value={c.value}>{c.label}</option>)}
              </select>
            </label>
            <button className="button button-primary" type="submit" disabled={asking || !question.trim()}>
              {asking ? 'Asking…' : 'Ask'}
            </button>
          </form>
          {asking && <p className="loading" role="status">Writing and running the query…</p>}
          {error && <p className="notice notice-error" role="alert">{error}</p>}
          {result && (
            <section className="ask-result" aria-live="polite">
              <h2>Generated SQL</h2>
              <pre className="ask-sql">{result.sql}</pre>
              <p className="ask-meta">Answered in {result.latency_seconds.toFixed(2)} s</p>
              {result.error ? (
                <p className="notice notice-error" role="alert">The query could not run: {result.error}</p>
              ) : result.rows.length === 0 ? (
                <p>No rows matched.</p>
              ) : (
                <>
                  <div className="table-wrap">
                    <table className="data-table">
                      <thead><tr>{result.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
                      <tbody>{result.rows.map((row, r) => (
                        <tr key={r}>{row.map((v, i) => <td key={i}>{cell(v)}</td>)}</tr>
                      ))}</tbody>
                    </table>
                  </div>
                  {result.truncated && <p className="ask-meta">Showing the first {result.rows.length} rows.</p>}
                </>
              )}
            </section>
          )}
        </>
      )}
    </main>
  )
}

export default Ask
