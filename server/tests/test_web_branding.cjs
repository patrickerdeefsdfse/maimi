// Recheck the native notice when upgrading DSH. Never auto-accept a changed dialog.
'use strict';
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { chromium } = require('playwright');
const read = name => readFileSync(resolve(__dirname, '../gateway/app', name), 'utf8');
const chrome = read('web_identity.py').split('CHROME = r"""')[1].split('"""')[0];
const css = read('plugin_admin_assets/entry.css');

function notice(id, en, extra = '') {
  const title = en ? 'Preview Notice' : '预览版说明';
  return '<section role="dialog" id="' + id + '" aria-label="' + title + '">' +
    '<h2 tabindex="-1">' + title + '</h2><div><div><p>DeepSeek Harness 0.3.0</p>' +
    '<p>Plugin API changes</p></div></div>' + extra +
    '<button>' + (en ? 'Continue' : '继续') + '</button></section>';
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || undefined });
  try {
    const page = await browser.newPage({ colorScheme: 'light' });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.setContent('<!doctype html><html data-maimi-web><head><title>DeepSeek Harness</title>' +
      '<style>' + css + '</style>' + chrome + '</head><body>' +
      '<script>window.clicked=0;document.addEventListener("click",()=>window.clicked++)</script>' +
      '<div data-phase="hero"><div class="_titleGroup_ab">探索未至之境<span class="_previewBadge_ab">预览版</span></div></div>' +
      '<span data-model-id="deepseek-v4" data-provider-id="default">DeepSeek V4</span>' +
      notice('cn', false) + notice('form', false, '<form><input></form>') +
      notice('link', true, '<a href="#terms">Terms</a>') + notice('choice', true, '<button>Cancel</button>') +
      '<div data-message-row>' + notice('quoted', false) + '</div></body></html>');
    await page.evaluate(html => document.body.insertAdjacentHTML('beforeend', html), notice('en', true));
    assert.equal(await page.title(), '麦格米特 MEGMEET');
    assert.equal(await page.locator('#cn h2').textContent(), '欢迎使用麦米办公助手');
    assert.equal(await page.locator('#en').getAttribute('aria-label'), 'Welcome to MEGMEET');
    assert.equal(await page.locator('[data-maimi-welcome]').count(), 2);
    assert.equal(await page.locator('#quoted h2').textContent(), '预览版说明');
    assert.equal(await page.locator('[data-phase="hero"]').innerText(), '探索未至之境');
    assert.equal(await page.locator('[data-model-id="deepseek-v4"]').textContent(), 'MEGMEET V4');
    const button = page.locator('#cn button');
    assert.equal(await button.evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(0, 110, 92)');
    await button.hover();
    assert.equal(await button.evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(0, 83, 69)');
    assert.equal(await page.evaluate(() => window.clicked), 0);
    await button.click();
    assert.equal(await page.evaluate(() => window.clicked), 1);
    assert.deepEqual(errors, []);
    console.log('PASS notice, changed workflows, title, message and model integrity');
  } finally {
    await browser.close();
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
