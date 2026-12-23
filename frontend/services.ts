export type User = {account:string, hospital:string, role:string}
export type Case = {
  id:string, doctor:string, doctor_name?:string|null, hospital:string, scenario:string, justification:string,
  status:string, review_until:string, opened_at:string, expires_at:string, review_note:string
}
export const scenarios:Record<string,string> = {
  accident:"Road traffic accident", unconscious:"Unconscious patient", cardiac:"Cardiac emergency",
  respiratory:"Respiratory emergency", allergy:"Suspected allergic reaction", poisoning:"Poisoning or overdose",
  pregnancy:"Pregnancy-related emergency", other:"Other critical emergency"
}
export const time = (value:string) => new Date(value).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', second:'2-digit'})
export const ref = (item:{id:string}) => item.id.slice(0,8).toUpperCase()

export async function api<T>(path:string, body?:object, poll=false):Promise<T> {
  const response = await fetch(path, {
    headers: {'Content-Type':'application/json', 'X-ECHIAS':'1', 'X-ECHIAS-Poll':poll?'1':'0'},
    ...(body ? {method:'POST', body:JSON.stringify(body)} : {}),
    cache:'no-store'
  })
  if (!response.ok) {
    if (response.status===401 && !path.endsWith('/login')) window.dispatchEvent(new Event('signed-out'))
    const detail = (await response.json().catch(()=>({}))).detail
    throw new Error(detail || 'Service unavailable. Try again.')
  }
  return response.json()
}
