import {useEffect, useState, type FormEvent} from 'react'
import {api, time, ref} from './services'

type State = {
  status: 'idle'|'waiting'|'corroborate'|'expired'|'unidentified'|'verified'
  pairing?: string, deadline:string, outcome:string, remaining:number, method:string
}

const reasons:Record<string,string> = {
  mismatch:'The checks did not agree. Start again with a fresh fingerprint.',
  capture_failed:'Poor sample quality. Reposition the finger and try again.',
  no_match:'No matching fingerprint found. Try another finger.',
  no_reference:'Fingerprint not enrolled.',
  match_ambiguous:'Multiple possible matches. Try a different finger.'
}
const methods:Record<string,string> = {
  dob:'fingerprint and date of birth', second_finger:'two distinct fingerprints',
  hospital:'fingerprint and independent hospital check'
}

export function Identity({id}:{id:string}){
  const path='/cases/'+id+'/identity'
  const [step,setStep]=useState<State>()
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  useEffect(()=>{
    if (busy || step?.status==='verified' || step?.status==='unidentified') return
    let stopped=false
    let timer:number
    async function refresh(){
      try{
        const state=await api<State>(path,undefined,true)
        if(!stopped)setStep(state)
      }catch(e){if(!stopped)setError((e as Error).message)}
      if(!stopped)timer=window.setTimeout(refresh,1500)
    }
    refresh()
    return ()=>{stopped=true;clearTimeout(timer)}
  },[busy,path,step?.status])
  async function submit(suffix='',body={}){
    setBusy(true);setError('')
    try{setStep(await api<State>(path+suffix,body))}
    catch(e){setError((e as Error).message)}
    finally{setBusy(false)}
  }
  function birth(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    submit('/dob',{dob:new FormData(e.currentTarget).get('dob')})
  }

  return <div className="space-y-4">
    {error && <p role="alert" className="text-red-800">{error}</p>}
    {!step ? 'Checking identity status…' :
      step.status==='verified'?<div><h2>Patient verified</h2><p>Confirmed by {methods[step.method]}. Medical disclosure still requires authorization.</p></div>:
      step.status==='unidentified'?<p>Patient unidentified. Attempt limit reached. Medical records remain locked.</p>:
      step.pairing ? <>
        <div className="bg-white rounded-lg p-4">
          <p className="kicker">Scanner pairing code</p>
          <code className="text-2xl tracking-wider">{step.pairing}</code>
          <p className="muted">Expires at {time(step.deadline)} · Enter this code on the scanner.</p>
        </div>
        {step.status==='waiting'?<div>
          {reasons[step.outcome] && <p className="text-red-800">{reasons[step.outcome]} Attempts left · {step.remaining}</p>}
          <h2>Waiting for fingerprint</h2>
        </div>:<>
          <h2>Confirm patient identity</h2>
          <p>Scan a different finger using the same code, enter the date of birth, or request an independent hospital check.</p>
          <form className="flex flex-wrap gap-3 items-end" onSubmit={birth}>
            <label>Date of birth<input type="date" required name="dob"/></label>
            <button disabled={busy} className="primary">Verify date</button>
          </form>
          {step.outcome==='review_requested'?<p>Waiting for the hospital to check an independent record.</p>:
            <button disabled={busy} className="outline-btn" onClick={()=>submit('/hospital')}>Request hospital check</button>}
        </>}
      </>:<>
        {step.status==='expired' && <p>Scan code expired. Request a fresh capture.</p>}
        <button className="primary" disabled={busy} onClick={()=>submit()}>Start fingerprint scan</button>
      </>}
  </div>
}

type Check = {id:string,doctor:string,deadline:string}

export function IndependentChecks(){
  const [checks,setChecks]=useState<Check[]>([])
  const [message,setMessage]=useState('')
  useEffect(()=>{
    let stop=false
    let timer:number
    async function refresh(){
      try{
        const rows=await api<Check[]>('/checks',undefined,true)
        if(!stop)setChecks(rows)
      }catch{if(!stop)setChecks([])}
      if(!stop)timer=window.setTimeout(refresh,2000)
    }
    refresh()
    return ()=>{stop=true;clearTimeout(timer)}
  },[])
  async function confirm(e:FormEvent<HTMLFormElement>,id:string){
    e.preventDefault()
    const values=new FormData(e.currentTarget)
    try{
      const result=await api<State>('/checks/'+id,{reference:values.get('reference'),record_checked:values.has('checked')})
      setMessage(result.status==='verified'?'Independent check confirmed.':'Identity not confirmed.')
      setChecks(rows=>rows.filter(c=>c.id!==id))
    }catch(e){setMessage((e as Error).message)}
  }
  return <>
    {message && <p role="status" className="mb-4">{message}</p>}
    {checks.map(c=><form key={c.id} className="card mb-5" onSubmit={e=>confirm(e,c.id)}>
      <p className="kicker">Independent identity check · Case {ref(c)} · {c.doctor}</p>
      <label>Patient reference from a separate hospital record
        <input name="reference" required pattern="ABHA[0-9]{6}" placeholder="ABHA followed by six digits"/>
      </label>
      <label><input required name="checked" className="!w-auto mr-2" type="checkbox"/>I checked the patient against an independent hospital record.</label>
      <button className="primary">Confirm identity</button>
    </form>)}
  </>
}
