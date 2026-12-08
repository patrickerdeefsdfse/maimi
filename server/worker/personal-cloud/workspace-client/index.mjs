// Keep the company Host and use the Client shipped with the same installed upstream build.
import fs from 'node:fs';
import {createRequire} from 'node:module';
const require = createRequire('/opt/dsh/package.json');
const manifest = require('@deepseek-ai/dsh-api-workspace-controller/package.json');
if (manifest.version !== '0.2.3-alpha.4' ||
    !fs.readFileSync(require.resolve('@deepseek-ai/dsh-api-workspace-controller/client'))
      .equals(fs.readFileSync(new URL('./client.js',import.meta.url)))) {
  throw Error('MAIMI_WORKSPACE_CLIENT_UPSTREAM_MISMATCH');
}
export function apply() {}
