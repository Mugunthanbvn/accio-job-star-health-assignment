import { useEffect, useRef, useState } from 'react'
import { DECISION, FLAG, TYPE, api, money, useData, when } from './api.js'

const FIELDS = {
  patient_name: 'Patient', age: 'Age', admission_date: 'Admitted', discharge_date: 'Discharged',
  diagnosis: 'Diagnosis', procedure: 'Procedure', bill_no: 'Bill number', policy_number: 'Policy number',
}

export default function ClaimView({ id, officer, ai }) {
  const { data: claim, error, reload } = useData('/claims/' + id, 5)
  const [spot, setSpot] = useState(null)      // {page, box}: the source being shown
  if (!claim) return <p className="empty">{error || 'Loading claim…'}</p>
  if (claim.status !== 'ready') return (
    <p className="empty">{claim.claim_id}: {claim.step}{claim.error ? `. ${claim.error}` : ` (${claim.progress}%)`}</p>
  )
  const r = claim.result
  const show = (page, box) => page && setSpot({ page, box, at: Date.now() })
  const active = spot || { page: claim.pages[0]?.number }

  return (
    <div className="split">
      <section>
        <p><a href="#/queue">← Queue</a></p>
        <div className="head">
          <div>
            <h1>{claim.claim_id}</h1>
            <p className="soft">{r.hospital || 'Hospital not found'}. {r.plan} plan, sum insured {money(r.member.SumInsured)}, policy since {r.member.FirstPolicyStartDate}</p>
          </div>
          <div className="amount"><span className={'tag ' + r.decision}>{DECISION[r.decision]}</span><b>{money(r.payable_amount)}</b><span className="soft">of {money(r.total_billed)}</span></div>
        </div>

        <p className="why">{r.reason}</p>
        <p><b>Claim type:</b> {TYPE[r.claim_type]}. <b>Rules:</b> {r.rules_version ? `${r.rules_version} policy year` : 'not applied yet'}</p>

        {Object.entries(r.flags).map(([flag, details]) => (
          <div key={flag} className="notice bad"><b>{FLAG[flag]}</b>{details.map((d) => <div key={d}>{d}</div>)}</div>
        ))}
        {r.notes.length > 0 && <div className="notice"><b>Please check</b>{r.notes.map((n) => <div key={n}>{n}</div>)}</div>}

        {r.rules_version && r.rules_version !== '2026' && <NetworkBox claim={claim} officer={officer} reload={reload} />}

        <h2>Details from the documents</h2>
        <p className="soft">Click a value to see where it was read.</p>
        <dl className="facts">
          {Object.entries(FIELDS).map(([key, label]) => {
            const f = r.fields[key]
            return (
              <div key={key}><dt>{label}</dt><dd>
                {f ? <button className="source" onClick={() => show(f.page, f.box)}>{String(f.value)} <small>p{f.page}{f.estimated ? ', estimate' : f.by === 'ai' ? ', read by AI' : f.conf < 70 ? ', check' : ''}</small></button> : <span className="soft">Not found</span>}
              </dd></div>
            )
          })}
        </dl>

        <h2>Bill, line by line</h2>
        <div className="scroll"><table>
          <thead><tr><th>Item</th><th className="num">Billed</th><th className="num">Payable</th><th>Why</th></tr></thead>
          <tbody>
            {r.lines.map((l, i) => (
              <tr key={i} className={l.payable < l.billed ? 'cut' : ''}>
                <td><button className="source" onClick={() => show(l.page, l.box)}>{l.name} <small>p{l.page}</small></button></td>
                <td className="num">{money(l.billed)}</td><td className="num">{money(l.payable)}</td>
                <td>{l.reason} <Clause n={l.clause} text={claim.clause_text} /></td>
              </tr>
            ))}
            {r.steps.map((s, i) => <tr key={'s' + i} className="step"><td colSpan="2">{s.label} <Clause n={s.clause} text={claim.clause_text} /></td><td className="num"><b>{money(s.amount)}</b></td><td /></tr>)}
          </tbody>
        </table></div>

        <h2>Policy wording used</h2>
        {r.ai.points.map((p, i) => <p key={i}><b>AI note:</b> {p.text} <q>{p.quote}</q> (clause {p.clause})</p>)}
        {r.ai.source !== 'ai' && (ai ? <NoteButton id={id} reload={reload} /> : <p className="soft">AI notes are off. The amounts do not depend on them.</p>)}
        <ul className="clauses">
          {Object.entries(claim.clause_text).map(([n, text]) => <li key={n} id={'clause-' + n}><b>{n}</b> {text}</li>)}
        </ul>

        <DecisionBox claim={claim} officer={officer} reload={reload} />
        {ai && <Chat id={id} show={show} />}

        <h2>History</h2>
        <ul className="history">{claim.audit.map((a, i) => <li key={i}><span className="soft">{when(a.at)}</span> {a.actor}: {a.action.replaceAll('_', ' ')}</li>)}</ul>
      </section>
      <Pages pages={claim.pages} active={active} show={show} />
    </div>
  )
}

function NoteButton({ id, reload }) {
  const [state, setState] = useState('')
  const ask = () => { setState('busy'); api(`/claims/${id}/note`, { ask: true }).then(reload).then(() => setState(''), (e) => setState(e.message)) }
  return <p><button disabled={state === 'busy'} onClick={ask}>{state === 'busy' ? 'Reading the policy…' : 'Explain with AI'}</button> {state && state !== 'busy' && <span className="error" role="alert">{state}</span>}</p>
}

function Clause({ n, text }) {
  return <button className="clause" title={text[n]} onClick={() => document.getElementById('clause-' + n)?.scrollIntoView({ block: 'center' })}>clause {n}</button>
}

function Pages({ pages, active, show }) {
  const mark = useRef(null)
  const page = pages.find((p) => p.number === active.page) || pages[0]
  useEffect(() => { mark.current?.scrollIntoView({ block: 'nearest' }) }, [active.at])
  if (!page) return <aside className="pages">No pages</aside>
  const [w, h] = page.size
  const box = active.box
  return (
    <aside className="pages">
      <div className="tabs small">{pages.map((p) => <button key={p.number} aria-pressed={p === page} onClick={() => show(p.number, null)}>{p.label}</button>)}</div>
      <div className="paper" style={{ aspectRatio: `${w} / ${h}` }}>
        <img src={`/api/page/${page.file_id}/${page.index}.jpg`} alt={page.label} />
        {box && <div ref={mark} className="mark" style={{ left: `${(box[0] - 8) / w * 100}%`, top: `${(box[1] - 6) / h * 100}%`, width: `${(box[2] + 16) / w * 100}%`, height: `${(box[3] + 12) / h * 100}%` }} />}
      </div>
      <p className="soft">{page.file}</p>
    </aside>
  )
}

function NetworkBox({ claim, officer, reload }) {
  const [remember, setRemember] = useState(false)
  const [error, setError] = useState('')
  const { network, network_from: from } = claim.result
  const set = (value) => api(`/claims/${claim.id}/network`, { officer, network: value, remember }).then(() => { setError(''); reload() }, (e) => setError(e.message))
  return (
    <div className="notice">
      <b>Network hospital: {network == null ? 'not known' : network ? 'yes' : 'no'}</b>{network != null && ` (from ${from})`}
      {!claim.decided_at && <div className="row">
        <button aria-pressed={network === true} onClick={() => set(true)}>In network</button>
        <button aria-pressed={network === false} onClick={() => set(false)}>Not in network</button>
        <label><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Remember for this hospital</label>
      </div>}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  )
}

function DecisionBox({ claim, officer, reload }) {
  const r = claim.result
  const [open, setOpen] = useState(false)
  const [decision, setDecision] = useState('partial')
  const [amount, setAmount] = useState(r.payable_amount)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  if (claim.decided_at) {
    const core = claim.core.at(-1)
    const state = { waiting: 'waiting to be sent', sent: 'sent, being checked', confirmed: 'confirmed', mismatch: 'does not match, please check', failed: 'could not be sent' }
    return (
      <div className="notice good">
        <b>{DECISION[claim.final_decision]}, {money(claim.final_amount)}</b> by {claim.officer} on {when(claim.decided_at)}{claim.overridden ? ' (override)' : ''}
        {claim.final_reason && <div>{claim.final_reason}</div>}
        {core && <div>Core system: {state[core.status]}{core.reference && `, reference ${core.reference}`}</div>}
      </div>
    )
  }
  const send = (body) => {
    setBusy(true)
    api(`/claims/${claim.id}/decision`, { officer, ...body }).then(() => { setError(''); reload() }, (e) => setError(e.message)).finally(() => setBusy(false))
  }
  return (
    <div className="decide">
      <h2>Your decision</h2>
      <div className="row">
        <button className="main" disabled={busy} onClick={() => send({ action: 'approve' })}>{r.decision === 'query' ? 'Send back as a query' : `Accept: ${DECISION[r.decision]}, ${money(r.payable_amount)}`}</button>
        <button onClick={() => setOpen(!open)} aria-expanded={open}>Override</button>
      </div>
      {open && (
        <form onSubmit={(e) => { e.preventDefault(); send({ action: 'override', decision, amount: Number(amount), reason }) }}>
          <label>Decision <select value={decision} onChange={(e) => { setDecision(e.target.value); if (e.target.value === 'reject') setAmount(0) }}>{Object.entries(DECISION).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label>Amount (₹) <input type="number" min="0" max={r.total_billed} value={amount} onChange={(e) => setAmount(e.target.value)} required /></label>
          <label className="wide">Reason <textarea value={reason} minLength="5" required onChange={(e) => setReason(e.target.value)} /></label>
          <button className="main" disabled={busy}>Save override</button>
        </form>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  )
}

function Chat({ id, show }) {
  const [question, setQuestion] = useState('')
  const [log, setLog] = useState([])
  const [busy, setBusy] = useState(false)
  const ask = (e) => {
    e.preventDefault()
    setBusy(true)
    api(`/claims/${id}/chat`, { question }).catch((err) => ({ answer: err.message, pages: [], clauses: [] }))
      .then((a) => { setLog((old) => [...old, { question, ...a }]); setQuestion('') }).finally(() => setBusy(false))
  }
  return (
    <div>
      <h2>Ask about this claim</h2>
      {log.map((l, i) => <div key={i} className="chat"><b>{l.question}</b><p>{l.answer}</p>
        {l.pages.map((p) => <button key={p} className="clause" onClick={() => show(p, null)}>page {p}</button>)}{l.clauses.map((c) => <span key={c} className="soft"> clause {c}</span>)}</div>)}
      <form className="row" onSubmit={ask}>
        <input value={question} onChange={(e) => setQuestion(e.target.value)} minLength="3" required aria-label="Question" placeholder="Why was the nursing charge reduced?" />
        <button disabled={busy}>{busy ? 'Reading…' : 'Ask'}</button>
      </form>
    </div>
  )
}
