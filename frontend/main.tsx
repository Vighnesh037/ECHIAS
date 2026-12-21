import { useState, useEffect, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { api, type User } from './services'
import { Doctor } from './doctor'
import { Hospital } from './hospital'
import './style.css'

const hospital = location.pathname === '/hospital'
const prefix = hospital ? '' : '/auth'

function App(){
  const [user,setUser] = useState<User|null>(null)
  const [loading,setLoading] = useState(true)
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  useEffect(()=>{
    const clear = ()=> setUser(null)
    window.addEventListener('signed-out',clear)
    api<User>(prefix+'/me').then(setUser).catch(clear).finally(()=>setLoading(false))
    return ()=>window.removeEventListener('signed-out',clear)
  },[])

  async function login(e:FormEvent<HTMLFormElement>){
    e.preventDefault()
    const fields = new FormData(e.currentTarget)
    const account = String(fields.get('account')).trim().toUpperCase()
    const body = hospital ? {account,password:fields.get('password')} :
      {account,hospital:String(fields.get('hospital')).trim().toUpperCase()}
    setBusy(true)
    setError('')
    try {setUser(await api<User>(prefix+'/login',body))}
    catch(err){setError((err as Error).message)}
    finally {setBusy(false)}
  }

  return <>
    <header className="bg-[#102e39] text-white">
      <div className="max-w-6xl mx-auto flex flex-wrap items-center justify-between gap-4 py-5 px-6">
        <div className="flex items-center gap-3">
          <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
            <rect width="32" height="32" rx="9" fill="#6ce4cf"/>
            <path d="M16 7v18M7 16h18" stroke="#102e39" strokeWidth="5"/>
          </svg>
          <strong className="tracking-widest text-lg">ECHIAS</strong>
          <span className="border-l border-white/25 pl-3 text-sm text-teal-100">{hospital?'Hospital review':'Doctor workspace'}</span>
        </div>
        {user && <div className="flex gap-4 text-sm items-center">
          {user.account}{!hospital && ' · '+user.hospital}
          <button className="border border-white/40 rounded-md px-3 py-1.5" onClick={async()=>{
            try{await api(prefix+'/logout',{});setUser(null);setError('')}
            catch{setError('Could not confirm sign out. Please retry.')}
          }}>Sign out</button>
        </div>}
      </div>
    </header>
    <main className="max-w-6xl mx-auto p-5 sm:p-8">
      {error && <p className="my-3 bg-red-50 p-4 text-red-900 rounded-xl" role="alert">{error}</p>}
      {loading?'Loading…':user ? (hospital?<Hospital/>:user.role==='doctor'?<Doctor/>:'Sign out to enter the doctor workspace.') :
        <form className="card max-w-md mx-auto mt-10 sm:mt-20" onSubmit={login}>
          <p className="kicker">Emergency access</p>
          <h1>{hospital?'Hospital sign in':'Doctor sign in'}</h1>
          <p className="muted">{hospital?'Review requests for your hospital before patient identification.':'Use your registered doctor ID and the hospital where you are treating the patient.'}</p>
          <label>{hospital?'Hospital ID':'Doctor ID'}<input required name="account" autoComplete="username" placeholder={hospital?'HFR ID':'HPR ID'}/></label>
          {hospital?<label>Password<input type="password" name="password" autoComplete="current-password" required/></label>:
            <label>Hospital ID<input required name="hospital" placeholder="HFR ID"/></label>}
          <button disabled={busy} className="primary w-full">{busy?'Signing in…':'Sign in'}</button>
        </form>}
      <footer className="text-center text-xs text-slate-500 mt-10">Synthetic data only · For demonstration use</footer>
    </main>
  </>
}

createRoot(document.getElementById('root')!).render(<App/>)
