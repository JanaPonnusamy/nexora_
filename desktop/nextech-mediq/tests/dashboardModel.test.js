import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  formatCompactInr, percentOf, monthKey, summarizeStockStores, barWidths, trendPoints, topSuppliers,
  niceTicks, stockCoverDays,
} from '../src/modules/dashboard/dashboardModel.js';

test('formatCompactInr uses Indian units and tolerates bad input', () => {
  assert.equal(formatCompactInr(122496417.8), '₹12.25 Cr');
  assert.equal(formatCompactInr(1114458.87), '₹11.14 L');
  assert.equal(formatCompactInr(12500), '₹12.5 K');
  assert.equal(formatCompactInr(-250000), '-₹2.50 L');
  assert.equal(formatCompactInr(null), '—');
  assert.equal(formatCompactInr('x'), '—');
});

test('percentOf never divides by zero or invents a value', () => {
  assert.equal(percentOf(25, 100), 25);
  assert.equal(percentOf(5, 0), null);
  assert.equal(percentOf(null, 10), null);
});

test('monthKey pads the month', () => {
  assert.equal(monthKey(new Date(2026, 10, 28)), '2026-11');
  assert.equal(monthKey(new Date(2026, 0, 3)), '2026-01');
});

test('summarizeStockStores totals real store rows and the non-moving share', () => {
  const s = summarizeStockStores([
    { stock_value: 100, non_moving_value: 25, products_analyzed: 10, non_moving_products: 4, dead_value: 5, expiry_risk_value: 2 },
    { stock_value: 300, non_moving_value: 75, products_analyzed: 30, non_moving_products: 6, dead_value: 15, expiry_risk_value: 8 },
  ]);
  assert.equal(s.stockValue, 400);
  assert.equal(s.nonMovingShare, 25);
  assert.equal(s.products, 40);
  assert.equal(summarizeStockStores([]).nonMovingShare, null);
});

test('barWidths scale to the largest value; trendPoints needs two points', () => {
  assert.deepEqual(barWidths([50, 100, 0]), [50, 100, 0]);
  assert.deepEqual(barWidths([0, 0]), [0, 0]);
  assert.equal(trendPoints([1], 100, 20), '');
  assert.equal(trendPoints([1, 2], 100, 20).split(' ').length, 2);
});

test('topSuppliers drops the unknown bucket and sorts by stock value', () => {
  const rows = [
    { Supplier: 'A', StockValue: 10 }, { Supplier: '(Unknown supplier)', StockValue: 999 }, { Supplier: 'B', StockValue: 30 },
  ];
  assert.deepEqual(topSuppliers(rows, 5).map((r) => r.Supplier), ['B', 'A']);
});

import { relativeTime, classTone, activityKind, humanizeAction, withShares } from '../src/modules/dashboard/dashboardModel.js';

test('relativeTime buckets by age and ignores bad input', () => {
  const now = Date.parse('2026-11-28T12:00:00Z');
  assert.equal(relativeTime('2026-11-28T11:59:40Z', now), 'just now');
  assert.equal(relativeTime('2026-11-28T11:30:00Z', now), '30 min ago');
  assert.equal(relativeTime('2026-11-28T09:00:00Z', now), '3 h ago');
  assert.equal(relativeTime('2026-11-26T12:00:00Z', now), '2 d ago');
  assert.equal(relativeTime('nope', now), '');
});

test('classTone maps the API keys and falls back to muted', () => {
  assert.equal(classTone('DEAD'), 'dead');
  assert.equal(classTone('ACTIVE'), 'ok');
  assert.equal(classTone('???'), 'muted');
});

test('activityKind and humanizeAction read audit entries', () => {
  assert.deepEqual(activityKind({ action: 'auth.login.success', category: 'auth', status: 'success' }), { icon: 'key', tone: 'accent' });
  assert.equal(activityKind({ action: 'auth.login.failed', status: 'failure' }).tone, 'bad');
  assert.equal(humanizeAction('auth.login.success'), 'Login success');
  assert.equal(humanizeAction(''), 'Activity');
});

test('withShares adds percent of total and survives a zero total', () => {
  assert.deepEqual(withShares([{ value: 1 }, { value: 3 }]).map((r) => r.pct), [25, 75]);
  assert.deepEqual(withShares([{ value: 0 }]).map((r) => r.pct), [0]);
});

test('niceTicks covers the max with round steps from zero', () => {
  // NMC month-to-date sales 59.48 L -> 0, 20 L, 40 L, 60 L
  assert.deepEqual(niceTicks(5948000), [0, 2000000, 4000000, 6000000]);
  const t = niceTicks(7304525);
  assert.equal(t[0], 0);
  assert.ok(t[t.length - 1] >= 7304525);
  assert.deepEqual(niceTicks(0), [0, 1]);
  assert.deepEqual(niceTicks(null), [0, 1]);
});

test('stockCoverDays divides stock by daily cost of sales', () => {
  // 30 L stock, 31 L sales with 6 L GP over 25 days -> 25 L cost / 25 = 1 L a day -> 30 days
  assert.equal(stockCoverDays(3000000, 3100000, 600000, 25), 30);
  assert.equal(stockCoverDays(100, 0, 0, 10), null);
  assert.equal(stockCoverDays(null, 100, 0, 10), null);
});
