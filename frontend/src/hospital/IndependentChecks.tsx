import {useState, useEffect, type FormEvent} from 'react'
import {api, ref} from '../shared/services'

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
      const result=await api<{status: string}>('/checks/'+id,{reference:values.get('reference'),record_checked:values.has('checked')})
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
