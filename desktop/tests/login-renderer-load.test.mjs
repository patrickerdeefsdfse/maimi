import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';

const html = readFileSync(new URL('../shell/renderer/company-login.html', import.meta.url), 'utf8');
const head = html.slice(0, html.indexOf('</head>'));

test('the login controller is discovered in the head and runs once after the controls have parsed', () => {
  const scripts = html.match(/<script\b[^>]*>/g);
  assert.equal(scripts.length, 1);
  assert.ok(head.includes(scripts[0]));
  assert.match(scripts[0], /\bsrc="company-login\.js"/);
  assert.match(scripts[0], /\bdefer\b/);
  assert.doesNotMatch(scripts[0], /\basync\b/);
  assert.match(head, /<link rel="stylesheet" href="company-login\.css">/);
  assert.match(html, /<h1 id="title">正在连接公司登录<\/h1>/);
});

test('login artwork reserves space without holding up the window load event', () => {
  // In Chromium, a matching preload can make a visible lazy image block
  // document load again. The host waits for that event before startup.
  assert.doesNotMatch(head, /<link\b[^>]*\bas="image"/);
  const images = html.match(/<img\b[^>]*>/g);
  assert.deepEqual(images.map(tag => tag.match(/\bsrc="([^"]+)"/)[1]),
    ['megmeet-wordmark.svg', 'chat-hero.png']);
  for (const image of images) {
    assert.match(image, /\bloading="lazy"/);
    assert.match(image, /\bdecoding="async"/);
    assert.match(image, /\bfetchpriority="high"/);
    assert.match(image, /\bwidth="[1-9]\d*"/);
    assert.match(image, /\bheight="[1-9]\d*"/);
  }
});
