import { DECISION, useData, when } from './api.js'

export function Numbers({ data }) {
  if (!data) return <p className="empty">Loading…</p>
  const minutes = data.turnaround_minutes
  const tiles = [
    ['Claims received', data.total],
    ['Waiting for an officer', data.ready],
    ['Decided', data.decided],
    ['Overridden by an officer', data.decided ? `${data.overridden} (${Math.round(data.overridden / data.decided * 100)}%)` : '0'],
    ['Machine time per claim', data.machine_seconds == null ? '–' : `${data.machine_seconds} s`],
    ['Received to decided', minutes == null ? '–' : minutes < 60 ? `${minutes} min` : `${(minutes / 60).toFixed(1)} h`],
  ]
  const slowest = Math.max(1, ...data.steps.map((s) => s.ms))
  return (
    <>
      <h1>Numbers</h1>
      <dl className="tiles">{tiles.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      <p className="soft">Times are the middle value (half are faster, half are slower).</p>
      <h2>Suggested decisions</h2>
      <table><tbody>{Object.entries(DECISION).map(([k, v]) => <tr key={k}><td>{v}</td><td className="num">{data.suggested[k] || 0}</td></tr>)}</tbody></table>
      <h2>Average time per step</h2>
      <table><tbody>{data.steps.map((s) => <tr key={s.step}><td>{s.step}</td><td className="num">{(s.ms / 1000).toFixed(1)} s</td><td className="wide"><div className="length" style={{ width: `${s.ms / slowest * 100}%` }} /></td></tr>)}</tbody></table>
      <h2>Sent to the core system</h2>
      {data.core.length ? <table><tbody>{data.core.map((c) => <tr key={c.status}><td>{c.status}</td><td className="num">{c.n}</td></tr>)}</tbody></table> : <p className="soft">Nothing sent yet.</p>}
    </>
  )
}

export function Audit() {
  const { data, error } = useData('/audit', 10)
  if (!data) return <p className="empty">{error || 'Loading…'}</p>
  return (
    <>
      <h1>Audit log</h1>
      <p className={'notice ' + (data.intact ? 'good' : 'bad')}>{data.intact ? 'The log is complete. No entry was changed or removed.' : 'Warning: the log was changed or an entry is missing.'}</p>
      <div className="scroll"><table>
        <thead><tr><th>Time</th><th>Claim</th><th>Who</th><th>What</th><th>Details</th></tr></thead>
        <tbody>{data.entries.map((e) => <tr key={e.id}><td className="soft">{when(e.at)}</td><td>{e.claim_id}</td><td>{e.actor}</td><td>{e.action.replaceAll('_', ' ')}</td><td><details><summary>Show</summary><pre>{JSON.stringify(JSON.parse(e.detail), null, 1)}</pre></details></td></tr>)}</tbody>
      </table></div>
    </>
  )
}
