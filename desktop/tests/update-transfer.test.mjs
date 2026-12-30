import test from 'node:test'
import assert from 'node:assert/strict'
import { TransferProgress } from '../shell/src/update-progress.ts'
import { presentDesktopUpdate } from '../shell/src/update-presentation.ts'
import { desktopUpdateJournalState } from '../shell/src/update-journal.ts'

test('progress keeps honest transfer boundaries through verification and another transfer', () => {
  const tracker = new TransferProgress()
  const step = (percent, transferred = Math.floor(percent * 1000)) => tracker.next({ percent, transferred })
  for (const p of [NaN, Infinity, -1, 101]) assert.equal(step(p), undefined)
  assert.deepEqual(step(96.8), { percent: 96 })
  assert.equal(step(96.9), undefined)
  assert.equal(step(95), undefined)
  assert.deepEqual(step(9), { percent: 9, segment: 2 })
  assert.deepEqual(step(100), { percent: 100, segment: 2 })
  assert.deepEqual(step(0), { percent: 0, segment: 3 })
  assert.deepEqual(new TransferProgress().next({percent: 1, transferred: 5}), { percent: 1 })
})

test('a rising byte count with a revised total is not a new transfer', () => {
  const tracker = new TransferProgress()
  assert.deepEqual(tracker.next({percent: 96, transferred: 960}), {percent: 96})
  assert.equal(tracker.next({percent: 48, transferred: 961}), undefined)
  assert.deepEqual(tracker.next({percent: 97, transferred: 1940}), {percent: 97})
  assert.deepEqual(tracker.next({percent: 9, transferred: 90}), {percent: 9, segment: 2})
})

test('only transfer number and public progress are sent to the UI and journal', () => {
  const state = {phase: 'downloading', percent: 9, segment: 2, message: 'internal'}
  const expected = {phase: 'downloading', percent: 9, segment: 2}
  for (const fn of [presentDesktopUpdate, desktopUpdateJournalState]) {
    assert.deepEqual(fn(state), expected)
    assert.equal(fn({...state, segment: 'invalid'}).segment, undefined)
    assert.equal(fn({phase: 'ready', segment: 2}).segment, undefined)
  }
})
