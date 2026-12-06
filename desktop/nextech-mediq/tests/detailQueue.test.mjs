import test from 'node:test';
import assert from 'node:assert/strict';
import { detailFetch, dropPrefetch, isSkipped } from '../src/modules/procurement-workspace/detailQueue.js';

const tick = () => new Promise((r) => setTimeout(r, 0));
function deferred() {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
}

test('prefetch waits until the selected row is served, one call at a time', async () => {
  const started = [];
  const gates = new Map();
  const call = (key) => () => { started.push(key); const d = deferred(); gates.set(key, d); return d.promise; };
  const pre = ['a', 'b'].map((k) => detailFetch(`t1|${k}`, call(`pre-${k}`), 'later'));
  pre.forEach((p) => p.catch(() => {}));
  // A 'later' call starts only while nothing 'now' is waiting: the first did.
  assert.deepEqual(started, ['pre-a']);
  const now = detailFetch('t1|now', call('now'));
  assert.deepEqual(started, ['pre-a', 'now']);
  gates.get('now').resolve(1);
  assert.equal(await now, 1);
  gates.get('pre-a').resolve(2);
  await tick(); await tick();
  assert.deepEqual(started, ['pre-a', 'now', 'pre-b']);
  gates.get('pre-b').resolve(3);
  assert.deepEqual(await Promise.all(pre), [2, 3]);
});

test("asking 'now' for a queued prefetch moves it ahead and shares the promise", async () => {
  const blockers = [1, 2, 3, 4].map(() => deferred());
  blockers.forEach((d, i) => detailFetch(`t2|busy${i}`, () => d.promise));
  let runs = 0;
  const pre = detailFetch('t2|x', () => { runs += 1; return 'x'; }, 'later');
  const now = detailFetch('t2|x', () => { runs += 1; return 'other'; });
  assert.equal(now, pre);
  blockers[0].resolve();
  assert.equal(await now, 'x');
  assert.equal(runs, 1);
  blockers.slice(1).forEach((d) => d.resolve());
});

test('dropPrefetch rejects prefetch that has not started', async () => {
  const blockers = [1, 2, 3, 4].map(() => deferred());
  blockers.forEach((d, i) => detailFetch(`t3|busy${i}`, () => d.promise));
  const pre = detailFetch('t3|y', () => 'y', 'later');
  dropPrefetch();
  await assert.rejects(pre, (e) => isSkipped(e));
  // ...and the key is free again.
  blockers.forEach((d) => d.resolve());
  await tick();
  assert.equal(await detailFetch('t3|y', () => 'fresh'), 'fresh');
});
