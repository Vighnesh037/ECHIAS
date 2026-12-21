import {useState, useEffect, type FormEvent} from 'react'
import {api, type Case, ref, scenarios, time} from './services'

export function Doctor(){
  const [active,setActive] = useState<Case|null>(null)
  const [recent,setRecent] = useState<Case[]>([])
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const [ready,setReady] = useState(false)

  useEffect(()=>{
    let stale=false
    if(!active) {
      api<Case[]>('/cases').then(rows=>{if(!stale)setRecent(rows)}).catch(e=>setError(e.message))
    }
    if(active && ['pending','approved'].includes(active.status)){
      const timer = setInterval(async()=>{
        try{
          const updated=await api<Case>('/cases/'+active.id,undefined,true)
          if(!stale){setActive(updated);setError('')}
        }catch{if(!stale)setError('Connection lost. Checking hospital status again…')}
      },2500)
      return ()=>{stale=true;clearInterval(timer)}
    }
    return ()=>{stale=true}
  },[active?.id,active?.status])

  async function open(path:string, data?:object){
    setBusy(true);setError('');setReady(false)
    try{setActive(await api<Case>(path,data))}
    catch(e){setError((e as Error).message)}
    finally{setBusy(false)}
  }
  function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    const data = new FormData(e.currentTarget)
    open('/cases',{scenario:data.get('scenario'),justification:data.get('justification')})
  }

  return <>
    {error && <p className="text-red-800 mb-4" role="alert">{error}</p>}
    {!active ? <div className="grid md:grid-cols-[3fr_2fr] gap-6 items-start">
      <form className="card" onSubmit={submit}>
        <p className="kicker">Emergency care</p>
        <h1>New emergency case</h1>
        <label>Emergency type<select name="scenario" required defaultValue="">
          <option value="" disabled>Select an emergency</option>
          {Object.entries(scenarios).map(([code,name])=><option key={code} value={code}>{name}</option>)}
        </select></label>
        <label>Reason for access<textarea required name="justification" minLength={5} maxLength={300} rows={3}
          placeholder="Briefly explain why emergency access is needed."/></label>
        <p className="muted">Your hospital will review this request. Leave patient names and identifiers out of the reason.</p>
        <button disabled={busy} className="primary w-full">Send for hospital approval</button>
      </form>
      <section className="card"><h2>This session</h2>
        {!recent.length && <p className="muted">Cases you open will appear here.</p>}
        {recent.map(row=><button key={row.id} disabled={busy} onClick={()=>open('/cases/'+row.id)}
          className="w-full flex items-center justify-between gap-2 text-left border-t border-slate-200 pt-4 hover:text-teal-800">
          <span>{scenarios[row.scenario]}<small className="block muted">{ref(row)} · {time(row.opened_at)}</small></span>
          <span className="tag">{row.status}</span>
        </button>)}
      </section>
    </div> : <section className="card max-w-2xl mx-auto" aria-live="polite">
      <p className="kicker">Case {ref(active)} · {active.hospital}</p>
      <h1>{scenarios[active.scenario]}</h1>
      <p className="break-words">{active.justification}</p>
      {active.status==='pending'?<div className="rounded-xl p-5 bg-amber-50 text-amber-950">
        <h2>Awaiting hospital approval</h2>
        <p className="mt-2">This screen updates automatically. The request expires at {time(active.review_until)}.</p>
      </div>:active.status==='approved'?<div className="rounded-xl p-5 bg-teal-50 text-teal-950">
        <h2>Hospital approved</h2>
        <p className="my-3">Approval expires at {time(active.expires_at)}.</p>
        {ready?<p>Identification authorized. Fingerprint capture is not connected yet.</p>:
          <button className="primary" disabled={busy || !!error} onClick={async()=>{
            try{await api('/cases/'+active.id+'/identification');setReady(true)}
            catch(e){setError((e as Error).message)}
          }}>Continue to identification</button>}
      </div>:<h2 className="capitalize">Case {active.status}</h2>}
      {active.review_note && <p className="break-words">Hospital note · {active.review_note}</p>}
      <div className="flex items-center justify-between gap-3">
        <button className="outline-btn" disabled={busy} onClick={()=>{setActive(null);setError('')}}>Back to cases</button>
        {['approved','pending'].includes(active.status)&&<button className="text-red-800" disabled={busy}
          onClick={()=>open('/cases/'+active.id+'/close',{})}>Close case</button>}
      </div>
    </section>}
  </>
}
