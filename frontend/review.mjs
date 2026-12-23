import {chromium} from 'playwright'
import {readFile} from 'node:fs/promises'
import assert from 'node:assert/strict'

const pilot = process.argv.includes('--pilot')
const account = pilot ? 'DR90044' : 'DR10001'
const site = pilot ? 'HFR9004' : 'HFR002'
const directory = pilot ? '../.echias_state/pilot/enrollment' : '../.echias_state/enrollment'
const browser = await chromium.launch({channel:'chrome',headless:true})
try {
  const doctor = await browser.newPage({viewport:{width:1280,height:820}})
  const hospital = await browser.newPage({viewport:{width:390,height:844}})
  const errors = []
  for (const page of [doctor,hospital]) {
    page.setDefaultTimeout(12000)
    page.on('pageerror', error => errors.push(error.message))
  }
  const button=(page,name)=>page.getByRole('button',{name,exact:true}).click()
  await doctor.goto('http://127.0.0.1:8281/')
  await doctor.getByLabel('Doctor ID').fill(account)
  await doctor.getByLabel('Hospital ID').fill(site)
  await button(doctor,'Sign in')
  if (pilot) {
    await doctor.getByText(/Kiran Rao.*DR90044/).waitFor()
    await doctor.getByText(/SIM Ernakulam Hospital.*HFR9004/).waitFor()
  }
  await doctor.getByLabel('Emergency type').selectOption('accident')
  await doctor.getByLabel('Reason for access').fill('Synthetic collision scenario')
  await button(doctor,'Send for hospital approval')
  await doctor.getByText('Awaiting hospital approval').waitFor()
  assert.equal(await doctor.getByText('Continue to identification').count(),0)
  const ref = (await doctor.locator('.kicker').innerText()).split(' ')[1]
  await hospital.goto('http://127.0.0.1:8282/hospital')
  await hospital.getByLabel('Hospital ID').fill(site)
  const data = JSON.parse(await readFile(directory+'/'+site+'.json','utf8'))
  await hospital.getByLabel('Password').fill(data.password)
  await button(hospital,'Sign in')
  const row=hospital.locator('article').filter({hasText:ref})
  await row.waitFor()
  if (pilot) {
    await hospital.getByText(/SIM Ernakulam Hospital.*HFR9004/).waitFor()
    await row.getByText(/Kiran Rao.*DR90044/).waitFor()
  }
  assert.ok(await hospital.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  await button(row,'Approve')
  await doctor.getByText('Hospital approved').waitFor()
  await button(doctor,'Continue to identification')
  await button(doctor,'Start fingerprint scan')
  const pairing=await doctor.locator('code').innerText()
  const scanner=await browser.newPage()
  scanner.on('pageerror', error=>errors.push(error.message))
  await scanner.goto('http://127.0.0.1:8283/scanner')
  await scanner.getByLabel('Scanner pairing code').fill(pairing)
  if (pilot) {
    await scanner.getByLabel('Sample patient').selectOption('114')
    await scanner.getByText(/ABHA900114.*1952-05-05/).waitFor()
  }
  const downloaded=scanner.waitForEvent('download')
  await scanner.getByText('Download sample PNG').click()
  const file=await (await downloaded).path()
  await button(scanner,'Upload PNG')
  await scanner.getByLabel('Simulator PNG').setInputFiles(file)
  await button(scanner,'Send fingerprint')
  await doctor.getByText('Confirm patient identity').waitFor()
  await button(scanner,'Simulate scan')
  await scanner.getByRole('combobox',{name:/Finger/}).selectOption('right_index')
  await button(scanner,'Send fingerprint')
  await doctor.getByText('Patient verified',{exact:true}).waitFor()
  await button(doctor,'Close case')
  await doctor.getByText('Case closed').waitFor()
  await button(doctor,'Sign out')
  await button(hospital,'Sign out')
  assert.deepEqual(errors,[])
  console.log('Chrome passed: approval, image download and upload, second finger scan, verification, closure and sign out')
} finally {
  await browser.close()
}
