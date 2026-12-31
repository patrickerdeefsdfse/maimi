import assert from 'node:assert/strict';
import test from 'node:test';
import {managedPluginProfile} from '../worker/dsh/plugins/managed/profile.mjs';

for (const variant of ['', 'r73/']) {
  test(`native office catalog and no legacy reader registration (${variant || 'source'})`, async () => {
    const policy = await import(`../worker/dsh/plugins/managed/${variant}policy.mjs`);
    for (const surface of ['desktop', 'web']) {
      const catalog = policy.publicCatalog(surface);
      assert.equal(catalog.dynamic_installation, false);
      assert.equal(catalog.plugins.some(p => p.name === 'dsh-files'), false);
      const office = catalog.plugins.filter(p => p.name === '@deepseek-ai/dsh-skill-office');
      assert.equal(office.length, 1);
      assert.equal(office[0].state, 'native');
      assert.equal(office[0].available, true);
      assert.equal(office[0].version, catalog.runtime);
      const [profile] = managedPluginProfile({surface});
      assert.ok(profile.insert.some(p => p.id === 'maimi-managed-plugins'));
      assert.equal(profile.insert.some(p => p.id === 'maimi-documents' || p.name.endsWith('/files/index.mjs')), false);
    }
    assert.throws(() => policy.publicCatalog('unknown'), /MANAGED_PLUGIN_SURFACE_REQUIRED/);
  });
}

for (const path of [
  '../worker/dsh/plugins/managed/files/index.mjs',
  '../worker/dsh/plugins/managed/r73/files/index.mjs',
  '../../desktop/runtime/plugins/managed/runtime/files/index.mjs',
]) {
  test(`old profiles may import ${path} without acquiring access to any service`, async () => {
    const plugin = await import(path);
    assert.deepEqual(Object.keys(plugin).sort(), ['apply', 'inject', 'name']);
    assert.equal(plugin.name, 'maimi-documents');
    assert.deepEqual(plugin.inject, []);
    const ctx = new Proxy({}, {
      get() { assert.fail('legacy plugin requested a host service'); },
      set() { assert.fail('legacy plugin changed the host'); },
    });
    for (const surface of ['desktop', 'web']) {
      await plugin.apply(ctx, {surface, readDocument() { assert.fail('unexpected document read'); }});
    }
  });
}
