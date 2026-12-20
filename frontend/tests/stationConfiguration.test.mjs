import test from 'node:test'
import assert from 'node:assert/strict'
import { buildStationChange, stationMode, emptyStationDraft } from '../src/utils/stationConfiguration.ts'

const printers = [
  {id: 1, name: 'Cocina', active: true},
  {id: 2, name: 'Bar', active: false},
  {id: 3, name: 'Parrilla', active: true}
]
const digital = {id: 10, name: 'Cocina', active: true, screen_enabled: true, printer_enabled: false, printer_id: null}
const traditional = {...digital, screen_enabled: false, printer_enabled: true, printer_id: 1}
const hybrid = {...traditional, screen_enabled: true}
const draft = (mode, printerId = null, name = 'Cocina') => ({name, mode, printerId})
const build = (d, original = null, list = printers) => buildStationChange(d, original, list)

test('default draft and three modes', () => {
  assert.deepEqual(emptyStationDraft(), {name:'',mode:'DIGITAL',printerId:null})
  assert.equal(stationMode(digital), 'DIGITAL')
  assert.equal(stationMode(traditional), 'TRADITIONAL')
  assert.equal(stationMode(hybrid), 'HYBRID')
  assert.equal(stationMode({...digital,screen_enabled:false}), null)
})
test('create digital without printer', () => {
  assert.deepEqual(build(draft('DIGITAL', 1, '  Cocina  ')),
    {kind:'create',payload:{name:'Cocina',screen_enabled:true,printer_enabled:false,printer_id:null}})
})
test('create traditional', () => {
  assert.deepEqual(build(draft('TRADITIONAL', 1)),
    {kind:'create',payload:{name:'Cocina',screen_enabled:false,printer_enabled:true,printer_id:1}})
})
test('create hybrid', () => {
  assert.deepEqual(build(draft('HYBRID', 3)),
    {kind:'create',payload:{name:'Cocina',screen_enabled:true,printer_enabled:true,printer_id:3}})
})
test('reject empty name and invalid mode', () => {
  assert.equal(build(draft('DIGITAL', null, '  ')).kind,'error')
  assert.equal(build(draft('UNKNOWN')).kind,'error')
})
test('reject missing, inactive and unknown printer when enabling', () => {
  for (const id of [null, 2, 999, 0, 1.5]) {
    assert.equal(build(draft('TRADITIONAL',id)).kind,'error')
    assert.equal(build(draft('HYBRID',id)).kind,'error')
  }
})
test('digital to hybrid sends coherent atomic configuration', () => {
  assert.deepEqual(build(draft('HYBRID',1),digital),{kind:'update',payload:{screen_enabled:true,printer_enabled:true,printer_id:1}})
})
test('traditional to digital disables and unassigns', () => {
  assert.deepEqual(build(draft('DIGITAL',1),traditional),{kind:'update',payload:{screen_enabled:true,printer_enabled:false,printer_id:null}})
})
test('hybrid to traditional keeps printer in same patch', () => {
  assert.deepEqual(build(draft('TRADITIONAL',1),hybrid),{kind:'update',payload:{screen_enabled:false,printer_enabled:true,printer_id:1}})
})
test('change printer requires active destination', () => {
  assert.equal(build(draft('HYBRID',2),hybrid).kind,'error')
  assert.deepEqual(build(draft('HYBRID',3),hybrid),{kind:'update',payload:{screen_enabled:true,printer_enabled:true,printer_id:3}})
})
test('rename with assigned inactive printer sends only name', () => {
  const existing = {...hybrid,printer_id:2}
  assert.deepEqual(build(draft('HYBRID',2,'  Nuevo '),existing),{kind:'update',payload:{name:'Nuevo'}})
  assert.equal(build(draft('TRADITIONAL',2),existing).kind,'error')
})
test('rename digital preserves dormant printer and unchanged skips PATCH', () => {
  const existing = {...digital, printer_id:2}
  assert.deepEqual(build(draft('DIGITAL',2,'Nuevo'),existing),{kind:'update',payload:{name:'Nuevo'}})
  assert.deepEqual(build(draft('DIGITAL',2),existing),{kind:'unchanged'})
  assert.deepEqual(build(draft('HYBRID',1),hybrid),{kind:'unchanged'})
})
