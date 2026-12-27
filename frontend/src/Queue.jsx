import { useState } from 'react'
import { DECISION, FLAG, TYPE, money, useData, when } from './api.js'

const TABS = {
  open: ['To decide', (c) => c.status === 'ready' && !c.decided_at],
  check: ['Needs a check', (c) => c.status === 'ready' && !c.decided_at && c.decision === 'query'],
  running: ['Being read', (c) => ['queued', 'processing'].includes(c.status)],
  failed: ['Failed', (c) => c.status === 'failed'],
  done: ['Decided', (c) => c.decided_at],
}

export default function Queue() {
  const { data, error } = useData('/claims', 4)
  const [tab, setTab] = useState('open')
  const [search, setSearch] = useState('')
  if (!data) return <p className="empty">{error || 'Loading claims…'}</p>
  const find = search.trim().toLowerCase()
  const shown = data.filter(TABS[tab][1]).filter((c) => !find ||
    [c.claim_id, c.patient_name, c.policy_number, c.hospital].join(' ').toLowerCase().includes(find))

  return (
    <>
      <div className="bar">
        <div className="tabs">
          {Object.entries(TABS).map(([key, [text, test]]) => (
            <button key={key} aria-pressed={tab === key} onClick={() => setTab(key)}>{text} <b>{data.filter(test).length}</b></button>
          ))}
        </div>
        <input type="search" placeholder="Claim, patient, policy or hospital" aria-label="Search claims" value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      {!shown.length ? <p className="empty">No claims here.</p> : (
        <div className="scroll"><table className="list">
          <thead><tr><th>Claim</th><th>Patient</th><th>Hospital</th><th>Type</th><th className="num">Billed</th><th className="num">Payable</th><th>{tab === 'done' ? 'Final decision' : 'Suggestion'}</th><th>Received</th></tr></thead>
          <tbody>{shown.map((c) => (
            <tr key={c.id}>
              <td><a href={'#/claim/' + c.id}>{c.claim_id}</a></td>
              <td>{c.patient_name || '–'}</td>
              <td>{c.hospital || '–'}</td>
              <td>{TYPE[c.claim_type] || '–'}</td>
              <td className="num">{money(c.total_billed)}</td>
              <td className="num">{money(c.decided_at ? c.final_amount : c.payable_amount)}</td>
              <td>
                {c.status === 'ready' ? <span className={'tag ' + (c.final_decision || c.decision)}>{DECISION[c.final_decision || c.decision]}</span>
                  : c.status === 'failed' ? <span className="tag reject">{c.error}</span>
                  : <span>{c.step} <progress max="100" value={c.progress} aria-label="Progress" /></span>}
                {c.overridden ? ' Overridden' : ''}
                {c.fraud_flags?.map((f) => <span key={f} className="flag">{FLAG[f]}</span>)}
              </td>
              <td className="soft">{when(c.received_at)}</td>
            </tr>))}
          </tbody>
        </table></div>
      )}
    </>
  )
}
