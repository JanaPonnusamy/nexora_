import test from 'node:test';
import assert from 'node:assert/strict';
import { senderHos } from './orderNoticeSender.js';

test('this HO first, then each extra HO once', () => {
  assert.deepEqual(senderHos({ whatsappPeerHos: 'HO32, HO32;HO73' }), ['', 'HO32', 'HO73']);
  assert.deepEqual(senderHos({}), ['']);
});
