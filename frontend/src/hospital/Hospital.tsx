import {useState, useEffect} from 'react'
import {api, type Case, scenarios, ref, time} from '../shared/services'
import {IndependentChecks} from './IndependentChecks'

function Review({item,done}:{item:Case,done:(message:string)=>void}){
  const [busy,setBusy]=useState(false)
  const [note,setNote]=useState('')
  async function decide(decision:string){
    setBusy(true)
    try{
      await api('/queue/'+item.id,{decision,note})
      done('Case '+ref(item)+' '+decision+'.')
    }catch(e){done((e as Error).message)}
    finally{setBusy(false)}
  }
  return <article className="card">
    <div className="flex justify-between gap-2 flex-wrap items-center">
      <p className="kicker">Case {ref(item)}</p>
      <span className="tag !bg-amber-50 !text-amber-900">Expires {time(item.review_until)}</span>
    </div>
    <h2>{scenarios[item.scenario]}</h2>
    <p className="break-words">{item.justification}</p>
    <div>
      <p className="font-semibold">{item.doctor_name && item.doctor_name+' · '}{item.doctor}</p>
      <p className="muted">Received {time(item.opened_at)} · Critical</p>
    </div>
    <label>Review note (optional)<input value={note} maxLength={180} onChange={e=>setNote(e.target.value)}/></label>
    <div className="flex gap-3">
      <button disabled={busy} className="primary grow" onClick={()=>decide('approved')}>Approve</button>
      <button disabled={busy} className="outline-btn !text-red-800" onClick={()=>decide('rejected')}>Reject</button>
    </div>
  </article>
}

export function Hospital(){
  const [items,setItems]=useState<Case[]|null>(null)
  const [message,setMessage]=useState('')
  const [error,setError]=useState(false)
  const [revision,setRevision]=useState(0)
  useEffect(()=>{
    let stale=false
    let timer:number
    async function refresh(){
      try{
        const rows=await api<Case[]>('/queue',undefined,true)
        if(!stale){setItems(rows);setError(false)}
      }catch{if(!stale)setError(true)}
      if(!stale)timer=window.setTimeout(refresh,2500)
    }
    refresh()
    return ()=>{stale=true;clearTimeout(timer)}
  },[revision])

  return <>
    <div className="mb-7 space-y-3">
      <p className="kicker">Emergency requests</p>
      <h1>Hospital review {items && '· '+items.length}</h1>
      <p className="muted">Confirm the request with the emergency department before approving. Approval enables patient identification only.</p>
    </div>
    <p role="status" className="text-teal-900 font-semibold mb-4">{message}</p>
    <IndependentChecks/>
    {error ? <div role="alert" className="card">Queue unavailable. Reconnecting…</div>:
      !items ? 'Loading…' : items.length===0 ?
      <div className="card text-center"><h2>No pending requests</h2><p className="muted">New cases appear here automatically.</p></div>:
      <div className="grid md:grid-cols-2 gap-5">
        {items.map(item=><Review key={item.id} item={item} done={text=>{setMessage(text);setRevision(r=>r+1)}}/>)}
      </div>}
  </>
}
