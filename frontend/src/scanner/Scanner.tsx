import {useState,useEffect,type FormEvent} from 'react'
import {createRoot} from 'react-dom/client'
import {api} from '../shared/services'
import '../style.css'

type Sample = {index:number,name:string}

function Scanner(){
  const [samples,setSamples]=useState<Sample[]>([])
  const [patient,setPatient]=useState('')
  const [finger,setFinger]=useState('left_index')
  const [card,setCard]=useState<{reference:string,dob:string}>()
  const [upload,setUpload]=useState(false)
  const [busy,setBusy]=useState(false)
  const [message,setMessage]=useState('')

  useEffect(()=>{
    api<Sample[]>('/samples').then(rows=>{
      setSamples(rows)
      if(rows.length)setPatient(String(rows[0].index))
      else setMessage('No simulator samples are enrolled.')
    }).catch(error=>setMessage(error.message))
  },[])
  useEffect(()=>{
    let stale=false
    setCard(undefined)
    if(/^[1-9][0-9]{0,3}$/.test(patient)){
      api<{reference:string,dob:string}>('/card/'+patient).then(c=>{if(!stale)setCard(c)})
        .catch(error=>{if(!stale)setMessage(error.message)})
    }
    return ()=>{stale=true}
  },[patient])
  async function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    const data=new FormData(e.currentTarget)
    setBusy(true);setMessage('')
    try{
      const pairing=String(data.get('pairing')).trim().toUpperCase()
      let body:object
      if(upload){
        const file=data.get('sample') as File
        if(file.size>9000)throw Error('Use only a simulator PNG.')
        const bytes=new Uint8Array(await file.arrayBuffer())
        body={pairing,png:btoa(String.fromCharCode(...bytes))}
      }else body={pairing,patient:Number(patient),finger,quality:data.get('quality')}
      const result=await api<{status:string,outcome:string}>(upload?'/upload':'/scan',body)
      setMessage(result.status==='verified'?'Patient verified.':result.status==='corroborate'?
        'Fingerprint received. Complete a second check.':'No verification. Check the doctor screen.')
    }catch(e){setMessage((e as Error).message)}
    finally{setBusy(false)}
  }
  return <main className="max-w-xl mx-auto p-5 sm:pt-10">
    <form className="card" onSubmit={submit}>
      <p className="kicker">ECHIAS · Development only</p>
      <h1>Synthetic scanner</h1>
      <p className="muted">Use generated samples only. Never upload a real fingerprint.</p>
      <label>Scanner pairing code<input required name="pairing" pattern="[A-Fa-f0-9]{12}" autoComplete="off" maxLength={12}/></label>
      <div className="grid sm:grid-cols-2 gap-4">
        <label>Sample patient{samples.length<=10?
          <select required disabled={!samples.length} value={patient} onChange={e=>{setPatient(e.target.value);setMessage('')}}>
            {samples.map(s=><option key={s.index} value={s.index}>{s.index} · {s.name}</option>)}
          </select>:
          <input type="number" value={patient} min="1" max="1000" required onChange={e=>{setPatient(e.target.value);setMessage('')}}/>}
        </label>
        <label>Finger<select value={finger} onChange={e=>setFinger(e.target.value)}>
          <option value="left_index">Left index</option><option value="right_index">Right index</option>
        </select></label>
      </div>
      {card && <div className="bg-slate-50 p-4 rounded-xl">
        <p className="muted">Synthetic record · {card.reference} · DOB {card.dob}</p>
        <a className="text-teal-800 underline" download href={'/fixture/'+patient+'/'+finger}>Download sample PNG</a>
      </div>}
      <div className="flex gap-2">
        <button className={upload?'outline-btn':'primary'} type="button" onClick={()=>setUpload(false)}>Simulate scan</button>
        <button className={upload?'primary':'outline-btn'} type="button" onClick={()=>setUpload(true)}>Upload PNG</button>
      </div>
      {upload?<label>Simulator PNG<input key={patient+finger} type="file" required name="sample" accept="image/png"/></label>:
        <label>Capture condition<select name="quality">
          <option value="normal">Normal</option><option value="damaged">Damaged</option><option value="unknown">Unenrolled</option>
        </select></label>}
      <button disabled={busy||(!upload&&!card)} className="primary w-full">{busy?'Sending…':'Send fingerprint'}</button>
      <p role="status">{message}</p>
    </form>
  </main>
}
createRoot(document.getElementById('root')!).render(<Scanner/>)
