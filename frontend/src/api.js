import { useCallback, useEffect, useState } from 'react'

export async function api(path, body) {
  const options = body instanceof FormData ? { method: 'POST', body }
    : body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}
  const reply = await fetch('/api' + path, options)
  const data = await reply.json().catch(() => ({}))
  if (!reply.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Something went wrong. Please check the form.')
  return data
}

// Load data now, and again every few seconds while the page is open.
export function useData(path, seconds) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const reload = useCallback(() => api(path).then((d) => { setData(d); setError('') }, (e) => setError(e.message)), [path])
  useEffect(() => {
    setData(null)
    reload()
    if (!seconds) return
    const timer = setInterval(reload, seconds * 1000)
    return () => clearInterval(timer)
  }, [reload, seconds])
  return { data, error, reload }
}

export const money = (n) => (n == null ? '–' : '₹' + Number(n).toLocaleString('en-IN'))
export const when = (t) => (t ? new Date(t).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '–')
export const DECISION = { approve: 'Approve', partial: 'Pay part', reject: 'Reject', query: 'Needs a check' }
export const FLAG = {
  duplicate_bill: 'Reused bill', impossible_dates: 'Impossible dates',
  total_mismatch: 'Wrong total', name_age_mismatch: 'Name or age differs',
}
export const TYPE = { inpatient: 'Inpatient', daycare: 'Day-care' }
