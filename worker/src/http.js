// Small HTTP helpers shared by Worker routes.

export const CORS_HEADERS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, HEAD, POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Authorization, Content-Type, X-Admin-Token, X-Pipeline-Token',
  'Access-Control-Expose-Headers': 'Content-Range, Accept-Ranges, Content-Length, Content-Type',
  'Access-Control-Max-Age': '86400',
};

export class HttpError extends Error {
  constructor(status, code, message, details = null) {
    super(message || code);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function corsHeaders(extra = {}) {
  return { ...CORS_HEADERS, ...extra };
}

export function json(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: corsHeaders({
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      ...extraHeaders,
    }),
  });
}

export function errorJson(status, code, message, details = null, extraHeaders = {}) {
  const payload = { ok: false, error: code, message: message || code };
  if (details != null) payload.details = details;
  return json(payload, status, extraHeaders);
}

export function preflight() {
  return new Response(null, { status: 204, headers: corsHeaders({ 'Cache-Control': 'no-store' }) });
}

/**
 * Read and parse a JSON request body with a hard byte limit.
 * @returns {Promise<any>}
 */
export async function readJson(request, maxBytes = 512 * 1024) {
  const lenHeader = request.headers.get('Content-Length');
  if (lenHeader && Number(lenHeader) > maxBytes) {
    throw new HttpError(413, 'payload_too_large', 'Слишком большой запрос');
  }
  let text;
  try {
    text = await request.text();
  } catch {
    throw new HttpError(400, 'bad_request', 'Не удалось прочитать тело запроса');
  }
  if (text.length > maxBytes) {
    throw new HttpError(413, 'payload_too_large', 'Слишком большой запрос');
  }
  if (!text.trim()) return {};
  try {
    const parsed = JSON.parse(text);
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
      throw new Error('not an object');
    }
    return parsed;
  } catch {
    throw new HttpError(400, 'invalid_json', 'Ожидался JSON-объект');
  }
}

export function methodNotAllowed(allow) {
  return errorJson(405, 'method_not_allowed', 'Метод не поддерживается', null, { Allow: allow });
}

export function bearerFromRequest(request) {
  const h = request.headers.get('Authorization') || '';
  return /^Bearer\s+/i.test(h);
}
