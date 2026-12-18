/**
 * The website's page-clearing endpoint (spec S16; the first installation's session 2.3, plan §4.3 item 4).
 *
 * After a committed change of the public read, the booking system (`engine/appointment_system/site_purge.py`)
 * sends one signed `POST` to the website's fixed clear address, and the website clears the pages it has
 * cached under the tag `abs-public`. This file is the website's half: it checks the call and asks the host
 * to clear. No dependency; Web Crypto only (Node 22, Vercel's functions, browsers' engines alike).
 *
 * The call: `Content-Type: application/json`; a body of at most 1024 bytes that is exactly
 * `{"revision": "<64 lowercase hex>", "timestamp": <integer seconds since 1970>}`; the header
 * `X-Site-Purge-Signature: <64 lowercase hex>` = HMAC-SHA-256 over the UTF-8 text
 * `site-purge|<origin>|<timestamp>|<revision>` with the UTF-8 bytes of `BOOKING_SITE_PURGE_KEY`; the timestamp
 * within 60 seconds of the website's clock. The check is the signature, the window, the size and the exact
 * body, never a browser origin. A replay inside the window only clears the cache again.
 *
 * Answers, all JSON `{code}` with `Cache-Control: no-store`: 200 `cleared`; 405 `method_not_allowed`
 * (`Allow: POST`); 413 `too_large`; 400 `invalid_request` (content type, JSON, keys, types); 401
 * `signature_invalid` (a wrong or missing signature, or a timestamp outside the window: one code);
 * 503 `temporarily_unavailable` (the key or the origin is not set, or clearing failed).
 *
 * The website passes `purge: (tags) => dangerouslyDeleteByTag(tags)` from `@vercel/functions`.
 */
export const PURGE_TAG = 'abs-public';
export const MAX_BODY = 1024;

const WINDOW_SECONDS = 60;
const HEX = /^[a-f0-9]{64}$/;
const KEY = /^[A-Za-z0-9_-]{43,128}$/;
const ORIGIN = /^https:\/\/[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?(?::[0-9]{1,5})?$/;
const JSON_TYPE = /^application\/json(?:\s*;\s*charset=utf-8)?$/i;
const HEADERS = {
  'Content-Type': 'application/json',
  'Cache-Control': 'no-store',
  'Referrer-Policy': 'no-referrer',
  'X-Content-Type-Options': 'nosniff',
};
const encoder = new TextEncoder();

function reply(status, code, extra = {}) {
  return new Response(JSON.stringify({ code }), { status, headers: { ...HEADERS, ...extra } });
}

/** The message both sides sign, as UTF-8 bytes. */
function message(origin, timestamp, revision) {
  return encoder.encode(`site-purge|${origin}|${timestamp}|${revision}`);
}

function hexBytes(value) {
  const bytes = new Uint8Array(value.length / 2);
  for (let i = 0; i < bytes.length; i += 1) bytes[i] = parseInt(value.slice(i * 2, i * 2 + 2), 16);
  return bytes;
}

async function hmacKey(key, usage) {
  return crypto.subtle.importKey('raw', encoder.encode(key), { name: 'HMAC', hash: 'SHA-256' }, false, [usage]);
}

/** The body, read up to one byte past the limit; `null` when it is too large, `undefined` for a bad length. */
async function bounded(request) {
  const declared = request.headers.get('content-length');
  if (declared !== null) {
    const length = declared.trim();
    if (!/^[0-9]{1,10}$/.test(length)) return undefined;
    if (Number(length) > MAX_BODY) return null;
  }
  if (!request.body) return new Uint8Array(0);
  const reader = request.body.getReader();
  const parts = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY) {
      reader.cancel().catch(() => {});
      return null;
    }
    parts.push(value);
  }
  const body = new Uint8Array(size);
  let at = 0;
  for (const part of parts) {
    body.set(part, at);
    at += part.byteLength;
  }
  return body;
}

/** The two fields when the body is exactly `{revision, timestamp}` of the right types, else `null`. */
function fields(bytes) {
  let value;
  try {
    value = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
  } catch {
    return null;
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return null;
  const keys = Object.keys(value);
  if (keys.length !== 2 || !keys.includes('revision') || !keys.includes('timestamp')) return null;
  const { revision, timestamp } = value;
  if (typeof revision !== 'string' || !HEX.test(revision)) return null;
  if (typeof timestamp !== 'number' || !Number.isSafeInteger(timestamp) || timestamp < 0) return null;
  return { revision, timestamp };
}

/**
 * Checks one clear call and, when it is good, clears the website's pages. Resolves a Fetch API Response;
 * never throws.
 * @param {Request} request
 * @param {{origin: string, key: string, purge: (tags: string[]) => Promise<void>, now?: () => number}} options
 */
export async function handleSitePurge(request, { origin, key, purge, now = () => Date.now() } = {}) {
  try {
    if (request.method !== 'POST') return reply(405, 'method_not_allowed', { Allow: 'POST' });
    if (typeof origin !== 'string' || !ORIGIN.test(origin) || typeof key !== 'string' || !KEY.test(key)
        || typeof purge !== 'function') {
      return reply(503, 'temporarily_unavailable');
    }
    const body = await bounded(request);
    if (body === null) return reply(413, 'too_large');
    if (body === undefined) return reply(400, 'invalid_request');
    if (!JSON_TYPE.test((request.headers.get('content-type') || '').trim())) return reply(400, 'invalid_request');
    const call = fields(body);
    if (call === null) return reply(400, 'invalid_request');
    const signature = request.headers.get('x-site-purge-signature') || '';
    const seconds = Math.floor(now() / 1000);
    if (!HEX.test(signature) || !Number.isFinite(seconds) || Math.abs(seconds - call.timestamp) > WINDOW_SECONDS) {
      return reply(401, 'signature_invalid');
    }
    // Web Crypto's verify compares in constant time.
    const good = await crypto.subtle.verify('HMAC', await hmacKey(key, 'verify'), hexBytes(signature),
      message(origin, call.timestamp, call.revision));
    if (!good) return reply(401, 'signature_invalid');
    try {
      await purge([PURGE_TAG]);
    } catch {
      return reply(503, 'temporarily_unavailable');
    }
    return reply(200, 'cleared');
  } catch {
    return reply(503, 'temporarily_unavailable');
  }
}

/** The 64-hex signature of one call (the website's checks on this computer and the hosted check use it). */
export async function signSitePurge({ origin, key, revision, timestamp }) {
  const value = await crypto.subtle.sign('HMAC', await hmacKey(key, 'sign'), message(origin, timestamp, revision));
  return Array.from(new Uint8Array(value), (byte) => byte.toString(16).padStart(2, '0')).join('');
}
