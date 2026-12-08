import {strict as assert} from 'node:assert';
import {once} from 'node:events';
import http from 'node:http';
import {test} from 'node:test';
import {startListener} from '../worker/personal-cloud/startup-listener.mjs';

test('bootstrap serves only a bounded authorized readiness wait until activation', async () => {
  const listener = startListener(req => req.headers.authorization === 'Bearer fixture', 0, '127.0.0.1');
  await once(listener.server, 'listening');
  const url = 'http://127.0.0.1:' + listener.server.address().port;
  const headers = {Authorization: 'Bearer fixture'};
  try {
    assert.equal((await fetch(url + '/__cloud/ready')).status, 503);
    assert.equal((await fetch(url + '/api/task', {headers})).status, 503);
    const waits = [];
    for (let i = 0; i < 4; i++) {
      const arrived = once(listener.server, 'request');
      waits.push(fetch(url + '/__cloud/ready', {headers}));
      await arrived;
    }
    assert.equal((await fetch(url + '/__cloud/ready', {headers})).status, 503);
    const deniedUpgrade = new Promise(resolve => {
      const req = http.get(url, {headers: {Connection: 'Upgrade', Upgrade: 'websocket'}});
      req.on('error', () => resolve(true));
      req.on('response', res => { res.resume(); resolve(res.statusCode === 503); });
      req.on('upgrade', (_res, socket) => { socket.destroy(); resolve(false); });
    });
    assert.equal(await deniedUpgrade, true);
    listener.activate((_req, res) => {res.end('authenticated-ready');});
    for (const response of await Promise.all(waits)) assert.equal(await response.text(), 'authenticated-ready');
  } finally {
    listener.server.close();
    listener.server.closeAllConnections();
  }
});
