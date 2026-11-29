import test from 'node:test';
import assert from 'node:assert/strict';
import { clearStoreGridCache, dropGridCache, gridCacheKey, readGridCache, writeGridCache } from '../src/modules/procurement-workspace/gridRowsCache.js';

test('grid cache: key separates store, process, supplier and mode', () => {
  assert.equal(gridCacheKey('NMV', 'qty'), 'NMV|qty||');
  assert.equal(gridCacheKey('NMV', 'supplier', 94, 'history'), 'NMV|supplier|94|history');
  assert.notEqual(gridCacheKey('NMV', 'qty'), gridCacheKey('NMS', 'qty'));
});

test('grid cache: write then read returns the rows; empty lists are not kept', () => {
  const key = gridCacheKey('T1', 'qty');
  assert.equal(readGridCache(key), null);
  writeGridCache(key, []);
  assert.equal(readGridCache(key), null);
  const rows = [{ key: '1', qty: 5 }];
  writeGridCache(key, rows);
  assert.deepEqual(readGridCache(key), rows);
  dropGridCache(key);
  assert.equal(readGridCache(key), null);
});

test('grid cache: a new order clears every grid of that store only', () => {
  writeGridCache(gridCacheKey('A', 'qty'), [{ key: '1' }]);
  writeGridCache(gridCacheKey('A', 'pending'), [{ key: '2' }]);
  writeGridCache(gridCacheKey('AB', 'qty'), [{ key: '3' }]);
  clearStoreGridCache('A');
  assert.equal(readGridCache(gridCacheKey('A', 'qty')), null);
  assert.equal(readGridCache(gridCacheKey('A', 'pending')), null);
  assert.deepEqual(readGridCache(gridCacheKey('AB', 'qty')), [{ key: '3' }]);
});
