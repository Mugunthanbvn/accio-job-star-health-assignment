import { useState } from 'react'
import { api } from './api.js'

export default function Upload() {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const send = (e) => {
    e.preventDefault()
    setBusy(true)
    api('/claims', new FormData(e.target)).then((r) => { window.location.hash = '#/claim/' + r.id }, (err) => { setError(err.message); setBusy(false) })
  }
  return (
    <form className="upload" onSubmit={send}>
      <h1>New claim</h1>
      <label>Claim number <input name="claim_id" required /></label>
      <label>Policy number <input name="policy_number" required placeholder="STH2400074" /></label>
      <label>Is this a network hospital? <select name="network"><option value="unknown">Not known</option><option value="yes">Yes</option><option value="no">No</option></select></label>
      <label>Documents (PDF or photos) <input type="file" name="files" multiple required accept=".pdf,image/*" /></label>
      <button className="main" disabled={busy}>{busy ? 'Sending…' : 'Send claim'}</button>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  )
}
