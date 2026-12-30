import test from 'node:test';
import assert from 'node:assert/strict';

import { extractToken, safeEqual, sha256Hex } from '../src/auth.js';

test('sha256Hex known vector', async () => {
  assert.equal(
    await sha256Hex('abc'),
    'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
  );
});

test('safeEqual accepts equal non-empty strings and rejects everything else', async () => {
  assert.equal(await safeEqual('secret-token-123', 'secret-token-123'), true);
  assert.equal(await safeEqual('secret-token-123', 'secret-token-124'), false);
  assert.equal(await safeEqual('', ''), false);
  assert.equal(await safeEqual('abc', ''), false);
  assert.equal(await safeEqual(null, 'abc'), false);
});

test('extractToken understands bearer and custom headers', () => {
  const mk = (headers) => new Request('https://example.com', { headers });
  assert.equal(extractToken(mk({ Authorization: 'Bearer abc123' })), 'abc123');
  assert.equal(extractToken(mk({ 'X-Admin-Token': ' adm ' })), 'adm');
  assert.equal(extractToken(mk({ 'X-Pipeline-Token': 'pipe' })), 'pipe');
  assert.equal(extractToken(mk({})), '');
});
