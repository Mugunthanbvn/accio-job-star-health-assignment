import { useEffect, useState } from 'react'
import { useData } from './api.js'
import Queue from './Queue.jsx'
import ClaimView from './ClaimView.jsx'
import Upload from './Upload.jsx'
import { Audit, Numbers } from './Reports.jsx'

const readHash = () => window.location.hash.slice(2) || 'queue'

export default function App() {
  const [page, setPage] = useState(readHash)
  const [officer, setOfficer] = useState(localStorage.getItem('officer') || 'Officer 1')
  const { data: numbers, error } = useData('/metrics', 5)

  useEffect(() => {
    const change = () => { setPage(readHash()); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])

  const [name, ref] = page.split('/')
  const link = (to, text) => <a href={'#/' + to} aria-current={name === to ? 'page' : undefined}>{text}</a>

  return (
    <>
      <header className="top">
        <strong>Starr Claims Workbench</strong>
        <nav>{link('queue', 'Queue')}{link('new', 'New claim')}{link('numbers', 'Numbers')}{link('audit', 'Audit log')}</nav>
        <label className="officer">Working as{' '}
          <select value={officer} onChange={(e) => { setOfficer(e.target.value); localStorage.setItem('officer', e.target.value) }}>
            {(numbers?.officers || [officer]).map((o) => <option key={o}>{o}</option>)}
          </select>
        </label>
      </header>
      {error && <p className="notice bad" role="alert">Cannot reach the server. Trying again…</p>}
      <main>
        {name === 'claim' ? <ClaimView key={ref} id={ref} officer={officer} ai={numbers?.ai} />
          : name === 'new' ? <Upload />
          : name === 'numbers' ? <Numbers data={numbers} />
          : name === 'audit' ? <Audit />
          : <Queue numbers={numbers} />}
      </main>
    </>
  )
}
