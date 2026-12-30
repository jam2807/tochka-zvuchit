// Token authentication helpers. Secrets live only in Worker secrets (env),
// never in D1/KV or client code. Comparison is constant-time via SHA-256 digests.

const encoder = new TextEncoder();

export async function sha256Hex(value) {
  const digest = await crypto.subtle.digest('SHA-256', encoder.encode(String(value)));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
}

export async function safeEqual(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || !a.length || !b.length) return false;
  const [ha, hb] = await Promise.all([crypto.subtle.digest('SHA-256', encoder.encode(a)), crypto.subtle.digest('SHA-256', encoder.encode(b))]);
  const ua = new Uint8Array(ha);
  const ub = new Uint8Array(hb);
  let diff = 0;
  for (let i = 0; i < ua.length; i++) diff |= ua[i] ^ ub[i];
  return diff === 0;
}

export function extractToken(request) {
  const auth = request.headers.get('Authorization') || '';
  const m = auth.match(/^Bearer\s+(.+)$/i);
  if (m) return m[1].trim();
  return (
    request.headers.get('X-Admin-Token') ||
    request.headers.get('X-Pipeline-Token') ||
    ''
  ).trim();
}

export async function isAdmin(request, env) {
  const expected = env.ADMIN_TOKEN;
  if (!expected) return false;
  const provided = extractToken(request);
  if (!provided) return false;
  return safeEqual(provided, expected);
}

export async function isPipeline(request, env) {
  const expected = env.PIPELINE_TOKEN;
  if (!expected) return false;
  const provided = extractToken(request);
  if (!provided) return false;
  return safeEqual(provided, expected);
}

export function randomId(prefix = '') {
  const uuid = crypto.randomUUID().replace(/-/g, '');
  return `${prefix}${uuid.slice(0, 16)}`;
}
