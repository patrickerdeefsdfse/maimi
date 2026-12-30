import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {getEventListeners} from 'node:events';
import {resolve} from 'node:path';
import {test} from 'node:test';
import {dragRequest} from '../shell/maimi/company-file-drag.mjs';

function fixture(send) {
  const child = new EventEmitter();
  const controller = new AbortController();
  const messages = [];
  child.connected = true;
  child.send = (row, done) => {
    messages.push(row);
    if (send) send(row, done);
    else done();
  };
  const start = () => dragRequest(child, 'fixture', controller.signal);
  const response = (index, value) => {
    child.emit('message', {type:'company-file-drag-result', id:messages[index].id, value});
  };
  const clean = () => {
    for (const name of ['message', 'exit', 'disconnect']) assert.equal(child.listenerCount(name), 0);
    assert.equal(getEventListeners(controller.signal, 'abort').length, 0);
  };
  return {child, controller, messages, start, response, clean};
}

test('simultaneous file drags resolve only their own request including an empty result', async () => {
  const {start, response, clean} = fixture();
  const a = start(), b = start();
  const file = {path:resolve('办公 样本.docx'), size:10, sha256:'a'.repeat(64)};
  response(1, file);
  response(0, null);
  assert.equal(await a, null);
  assert.deepEqual(await b, file);
  clean();
});

test('a stopped workspace immediately releases a pending file drag and ignores a late result', async () => {
  const {child, start, response, clean} = fixture();
  const pending = start();
  child.connected = false;
  child.emit('disconnect');
  // Sending a tardy reply also lets a previous implementation exit without waiting for the timer.
  response(0, null);
  await assert.rejects(pending, /stopped/);
  clean();
});

test('a cancelled file drag before sending never asks the host to start or cancel', async () => {
  const {controller, start, messages, clean} = fixture();
  controller.abort();
  await assert.rejects(start(), /cancelled/);
  assert.equal(messages.length, 0);
  clean();
});

test('a send failure during desktop exit leaves no listeners', async () => {
  const {start, clean, child} = fixture(() => { throw Error('closed'); });
  await assert.rejects(start());
  try { clean(); } finally { child.connected = false; child.emit('exit'); }
});

test('file metadata that is still incomplete is rejected without throwing through the event loop', async () => {
  const {child, start, response, clean} = fixture();
  const pending = assert.rejects(start());
  try {
    assert.doesNotThrow(() => response(0, {size:0}));
  } finally {
    child.emit('exit');
    await pending;
  }
  clean();
});

test('cancellation handles a channel closing between the connected check and send', async () => {
  const {controller, start, messages, clean} = fixture((row, done) => {
    if (row.type === 'company-file-drag-cancel') throw Error('closed');
    done();
  });
  const pending = assert.rejects(start(), /cancelled/);
  controller.abort();
  await pending;
  assert.equal(messages.length, 2);
  clean();
});
