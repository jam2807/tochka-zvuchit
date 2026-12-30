import test from 'node:test';
import assert from 'node:assert/strict';

import { dispatchWorkflow } from '../src/github.js';
import { withFetch } from '../test-support/fakes.js';

const ENV = { GITHUB_TOKEN: 'test-token-abc', GITHUB_REPO: 'owner/repo', GITHUB_REF: 'main' };

test('dispatchWorkflow skips cleanly when not configured or the workflow name is invalid', async () => {
  const notConfigured = await dispatchWorkflow({}, 'news.yml');
  assert.equal(notConfigured.ok, false);
  assert.equal(notConfigured.skipped, true);
  assert.equal(notConfigured.reason, 'not_configured');

  const badRepo = await dispatchWorkflow({ ...ENV, GITHUB_REPO: 'not-a-repo' }, 'news.yml');
  assert.equal(badRepo.skipped, true);
  assert.equal(badRepo.reason, 'bad_repo');

  const badWorkflow = await dispatchWorkflow(ENV, '../evil.yml');
  assert.equal(badWorkflow.skipped, true);
  assert.equal(badWorkflow.reason, 'bad_workflow_name');
});

test('dispatchWorkflow posts a valid workflow_dispatch request', async () => {
  await withFetch(
    async () => new Response(null, { status: 204 }),
    async (calls) => {
      const result = await dispatchWorkflow(ENV, 'news.yml', { reason: 'admin-start', 'bad key': 'x', empty: null });
      assert.equal(result.ok, true);
      assert.equal(result.skipped, false);
      assert.equal(result.status, 204);
      assert.equal(calls.length, 1);
      assert.equal(calls[0].method, 'POST');
      assert.equal(calls[0].url, 'https://api.github.com/repos/owner/repo/actions/workflows/news.yml/dispatches');
      assert.equal(calls[0].headers.Authorization, 'Bearer test-token-abc');
      assert.equal(calls[0].headers.Accept, 'application/vnd.github+json');
      assert.deepEqual(JSON.parse(calls[0].body), {
        ref: 'main',
        inputs: { reason: 'admin-start', empty: '' },
      });
    },
  );
});

test('dispatchWorkflow reports GitHub errors and network failures without throwing', async () => {
  await withFetch(
    async () =>
      new Response(JSON.stringify({ message: 'Resource not accessible by personal access token' }), {
        status: 403,
        headers: { 'Content-Type': 'application/json' },
      }),
    async () => {
      const result = await dispatchWorkflow(ENV, 'news.yml');
      assert.equal(result.ok, false);
      assert.equal(result.skipped, false);
      assert.equal(result.status, 403);
      assert.match(result.message, /Resource not accessible/);
    },
  );

  await withFetch(
    async () => {
      throw new Error('network down');
    },
    async () => {
      const result = await dispatchWorkflow(ENV, 'news.yml');
      assert.equal(result.ok, false);
      assert.match(result.message, /Сеть недоступна/);
    },
  );
});
