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
