// node --experimental-strip-types --test tests/refreshQueue.test.mjs
// Node 22.6+ (TypeScript strip types).
import test from 'node:test'
import assert from 'node:assert/strict'
import { createRefreshQueue } from '../src/utils/refreshQueue.ts'

test('consolidates requests and waits for trailing invalidation', async () => {
  let calls = 0
  let release
  const q = createRefreshQueue(async () => {
    calls++
    if (calls === 1) await new Promise(resolve => { release = resolve })
  }, assert.fail)
  const a = q.request()
  await Promise.resolve()
  const b = q.request()
  const c = q.request()
  assert.equal(a, b)
  assert.equal(b, c)
  release()
  await Promise.all([a, b, c])
  assert.equal(calls, 2)
  await q.request()
  assert.equal(calls, 3)
})

test('failed load does not permanently block retry', async () => {
  let calls = 0
  let errors = 0
  const q = createRefreshQueue(async () => {
    if (++calls === 1) throw Error('offline')
  }, () => { errors++ })
  await q.request()
  await q.request()
  assert.equal(errors, 1)
  assert.equal(calls, 2)
})

test('disposed queue ignores further requests and errors', async () => {
  let calls = 0
  let errors = 0
  let release
  const q = createRefreshQueue(async () => {
    calls++
    await new Promise(resolve => { release = resolve })
    throw Error('late error')
  }, () => { errors++ })
  const a = q.request()
  await Promise.resolve()
  q.request()
  q.dispose()
  release()
  await a
  await q.request()
  assert.equal(calls, 1)
  assert.equal(errors, 0)
})
