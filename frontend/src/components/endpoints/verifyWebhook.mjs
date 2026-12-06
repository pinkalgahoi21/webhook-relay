// Node.js receiver. Pass req.rawHeaders and the original body Buffer, before JSON parsing.
import { createHmac, timingSafeEqual } from 'node:crypto';

export function verifyWebhook(secret, body, rawHeaders, now = Math.floor(Date.now() / 1000)) {
  if (typeof secret !== 'string' || !secret || !Buffer.isBuffer(body) || !Array.isArray(rawHeaders) || rawHeaders.length % 2) return null;
  const names = ['x-webhook-id', 'x-webhook-event-id', 'x-webhook-event', 'x-webhook-signature'];
  const fields = new Map();
  for (let i = 0; i < rawHeaders.length; i += 2) {
    if (typeof rawHeaders[i] !== 'string') return null;
    const name = rawHeaders[i].toLowerCase();
    if (!names.includes(name)) continue;
    const value = rawHeaders[i + 1];
    if (fields.has(name) || typeof value !== 'string' || value.length > 255) return null;
    fields.set(name, value);
  }
  if (fields.size !== names.length) return null;
  const [deliveryId, eventId, eventType, signature] = names.map(name => fields.get(name));
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
  if (![deliveryId, eventId].every(id => id.length === 36 && uuid.test(id))) return null;
  if (!eventType.length || /[^!-~]/.test(eventType)) return null;
  const parts = /^t=(0|[1-9][0-9]{0,10}),v2=([0-9a-f]{64})(?:,v1=[0-9a-f]{64})?$/.exec(signature);
  if (!parts || parts[0] !== signature || Math.abs(now - Number(parts[1])) > 300) return null;
  const prefix = ['whr.v2', parts[1], deliveryId, eventId, eventType, ''].join('\n');
  const expected = createHmac('sha256', Buffer.from(secret, 'utf8')).update(prefix, 'ascii').update(body).digest();
  return timingSafeEqual(expected, Buffer.from(parts[2], 'hex')) ? { deliveryId, eventId, eventType } : null;
}
