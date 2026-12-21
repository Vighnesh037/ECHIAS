import {chromium} from 'playwright'
import {readFile} from 'node:fs/promises'
import assert from 'node:assert/strict'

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
  await doctor.goto('http://127.0.0.1:8181/')
  await doctor.getByLabel('Doctor ID').fill('DR10001')
  await doctor.getByLabel('Hospital ID').fill('HFR002')
  await button(doctor,'Sign in')
  await doctor.getByLabel('Emergency type').selectOption('accident')
  await doctor.getByLabel('Reason for access').fill('Synthetic collision scenario')
  await button(doctor,'Send for hospital approval')
  await doctor.getByText('Awaiting hospital approval').waitFor()
  assert.equal(await doctor.getByText('Continue to identification').count(),0)
  const ref = (await doctor.locator('.kicker').innerText()).split(' ')[1]
  await hospital.goto('http://127.0.0.1:8182/hospital')
  await hospital.getByLabel('Hospital ID').fill('HFR002')
  const data = JSON.parse(await readFile('../.echias_state/enrollment/HFR002.json','utf8'))
  await hospital.getByLabel('Password').fill(data.password)
  await button(hospital,'Sign in')
  const row=hospital.locator('article').filter({hasText:ref})
  await row.waitFor()
  assert.ok(await hospital.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  await button(row,'Approve')
  await doctor.getByText('Hospital approved').waitFor()
  await button(doctor,'Continue to identification')
  await doctor.getByText(/Identification authorized/).waitFor()
  await button(doctor,'Close case')
  await doctor.getByText('Case closed').waitFor()
  await button(doctor,'Sign out')
  await button(hospital,'Sign out')
  assert.deepEqual(errors,[])
  console.log('Chrome passed: doctor request, mobile review, automatic approval update, identification gate, closure and sign out')
} finally {
  await browser.close()
}
