import test from 'node:test';
import assert from 'node:assert/strict';
import { detailFetch, dropPrefetch, isSkipped } from '../src/modules/procurement-workspace/detailQueue.js';

const tick = () => new Promise((r) => setTimeout(r, 0));
function deferred() {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
}

test('prefetch runs two at a time, nearest row first, and never ahead of the selected row', async () => {
  const started = [];
  const gates = new Map();
  const call = (key) => () => { started.push(key); const d = deferred(); gates.set(key, d); return d.promise; };
  // Fill the 4 slots so everything below has to queue.
  const busy = [1, 2, 3, 4].map((i) => detailFetch(`t1|busy${i}`, call(`busy${i}`)));
  const pre = [['far', 3], ['next', 1], ['mid', 2]].map(([k, rank]) => detailFetch(`t1|${k}`, call(k), 'later', rank));
  pre.forEach((p) => p.catch(() => {}));
  const now = detailFetch('t1|now', call('now'));
  gates.get('busy1').resolve();
  await tick(); await tick();
  assert.deepEqual(started.slice(4), ['now']);
  gates.get('busy2').resolve();
  gates.get('busy3').resolve();
  await tick(); await tick();
  assert.deepEqual(started.slice(4), ['now', 'next', 'mid']);
  gates.get('now').resolve(1);
  assert.equal(await now, 1);
  ['busy4', 'next', 'mid'].forEach((k) => gates.get(k).resolve());
  await tick(); await tick();
  assert.deepEqual(started.slice(4), ['now', 'next', 'mid', 'far']);
  gates.get('far').resolve();
  await Promise.all([...busy, ...pre]);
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
