import assert from 'node:assert/strict';
import test from 'node:test';
import { discoverProductViewer } from '../scripts/lib/open-viewer.mjs';

test('finds Sindri after another application occupies port 3000', async () => {
  const result = await discoverProductViewer(async (url) => ({
    ok: true,
    text: async () => url === 'http://localhost:3001/'
      ? '<html><title>Sindri Product Viewer</title></html>'
      : '<html><title>LowEnd Offers</title></html>',
  }));
  assert.equal(result, 'http://localhost:3001/');
});

test('does not reuse an unrelated web application', async () => {
  assert.equal(await discoverProductViewer(async () => ({ok: true, text: async () => '<title>LowEnd Offers</title>'})), null);
});
