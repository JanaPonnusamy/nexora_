import test from 'node:test';
import assert from 'node:assert/strict';
import { senderHos } from './orderNoticeSender.js';
import { isPeerUrl } from './api/client.js';

test('this HO first, then each extra HO once', () => {
  assert.deepEqual(senderHos({ whatsappPeerHos: 'http://192.168.10.32:8000, http://192.168.10.32:8000;HO73' }),
    ['', 'http://192.168.10.32:8000', 'HO73']);
  assert.deepEqual(senderHos({}), ['']);
});

test('a URL is signed in to directly, a code goes through the platform HO', () => {
  assert.equal(isPeerUrl('http://192.168.10.32:8000'), true);
  assert.equal(isPeerUrl('HO32'), false);
  assert.equal(isPeerUrl(''), false);
});

test('a peer session is signed in again once it is 10 hours old', async () => {
  const { peerSessionFresh } = await import('./orderNoticeSender.js');
  const now = Date.now();
  assert.equal(peerSessionFresh({ savedAt: now - 60 * 1000 }, now), true);
  assert.equal(peerSessionFresh({ savedAt: now - 11 * 60 * 60 * 1000 }, now), false);
  assert.equal(peerSessionFresh({}, now), false);
  assert.equal(peerSessionFresh(undefined, now), false);
});
