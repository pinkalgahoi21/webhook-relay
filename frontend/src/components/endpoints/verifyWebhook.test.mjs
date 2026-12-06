// @vitest-environment node
import { expect, test } from 'vitest';
import { verifyWebhook } from './verifyWebhook.mjs';

test('dashboard example verifies the published wire vector and rejects ambiguous headers', () => {
  const secret = 'example-only-not-a-live-key';
  const now = 1700000000;
  const body = Buffer.from('{"amount":7}');
  const fields = [
    'X-Webhook-Id', '11111111-1111-4111-8111-111111111111',
    'X-Webhook-Event-Id', '22222222-2222-4222-8222-222222222222',
    'X-Webhook-Event', 'order.created',
    'X-Webhook-Signature', 't=1700000000,v2=86fc98e31c6652a4b98db80c86f846c5e1abb2cc7bff4bfa6bbf60c06a89610c',
  ];
  expect(verifyWebhook(secret, body, fields, now)?.eventType).toBe('order.created');
  expect(verifyWebhook(secret, body, [...fields, ...fields.slice(0, 2)], now)).toBeNull();
  const changed = [...fields];
  changed[5] = 'order.cancelled';
  expect(verifyWebhook(secret, body, changed, now)).toBeNull();
});
