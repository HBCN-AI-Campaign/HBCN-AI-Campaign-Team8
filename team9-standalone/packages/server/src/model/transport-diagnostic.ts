import { logEvent } from '../runtime/logging.js';

/** What a cloud request that got no HTTP response looked like at the socket. The call's result stays unknown either way;
 * these only say what was seen, so the cause can be told without the provider's or the platform's message text. */
export type TransportDiagnostic =
  | 'azure_transport_not_connected' | 'azure_transport_reset' | 'azure_transport_tls' | 'azure_transport_timeout'
  | 'azure_transport_redirect' | 'azure_transport_invalid_request' | 'azure_transport_error';

const NOT_CONNECTED = new Set(['ENOTFOUND', 'EAI_AGAIN', 'ECONNREFUSED', 'ENETUNREACH', 'EHOSTUNREACH', 'ETIMEDOUT', 'EADDRNOTAVAIL', 'UND_ERR_CONNECT_TIMEOUT']);
const RESET = new Set(['ECONNRESET', 'EPIPE', 'ECONNABORTED', 'UND_ERR_SOCKET', 'UND_ERR_CLOSED']);
const TIMEOUT = new Set(['UND_ERR_HEADERS_TIMEOUT', 'UND_ERR_BODY_TIMEOUT']);
const TLS = /^(?:ERR_TLS_|ERR_SSL_|ERR_OSSL_|CERT_|UNABLE_TO_|SELF_SIGNED_|DEPTH_ZERO_SELF_SIGNED_CERT$|HOSTNAME_MISMATCH$|EPROTO$)/u;
const INVALID_REQUEST = /^(?:ERR_INVALID_|ERR_HTTP_INVALID_|UND_ERR_INVALID_ARG$|UND_ERR_NOT_SUPPORTED$)/u;
/** Only an identifier-shaped platform code is ever kept; anything else is dropped. */
const PLATFORM_CODE = /^[A-Z][A-Z0-9_]{2,48}$/u;

/** The error itself, its `cause` chain and the members of an AggregateError, breadth first and bounded. */
function chain(error: unknown): object[] {
  const seen: object[] = [], queue: unknown[] = [error];
  while (queue.length && seen.length < 16) {
    const next = queue.shift();
    if (!next || typeof next !== 'object' || seen.includes(next)) continue;
    seen.push(next);
    const item = next as { cause?: unknown; errors?: unknown };
    queue.push(item.cause);
    if (Array.isArray(item.errors)) queue.push(...item.errors.slice(0, 8));
  }
  return seen;
}

/** Classify a rejected `fetch`. Platform error codes decide; two fixed platform messages that carry no code (fetch's
 * refusal to follow a redirect and its rejection of a header or port) are compared, never stored. */
export function classifyTransportFailure(error: unknown): { diagnostic: TransportDiagnostic; platformCode?: string } {
  const nodes = chain(error);
  const codes = nodes.flatMap(node => {const code = (node as { code?: unknown }).code; return typeof code === 'string' && PLATFORM_CODE.test(code) ? [code] : [];});
  const platformCode = codes[0];
  const result = (diagnostic: TransportDiagnostic) => ({ diagnostic, ...(platformCode ? { platformCode } : {}) });
  if (codes.some(code => NOT_CONNECTED.has(code))) return result('azure_transport_not_connected');
  if (codes.some(code => RESET.has(code))) return result('azure_transport_reset');
  if (codes.some(code => TLS.test(code))) return result('azure_transport_tls');
  if (codes.some(code => TIMEOUT.has(code))) return result('azure_transport_timeout');
  if (codes.some(code => INVALID_REQUEST.test(code))) return result('azure_transport_invalid_request');
  const messages = nodes.flatMap(node => node instanceof Error ? [node.message] : []);
  if (messages.includes('unexpected redirect')) return result('azure_transport_redirect');
  if (messages.includes('bad port') || nodes.some(node => node instanceof TypeError && /^Headers\.(?:append|set): /u.test(node.message)))
    return result('azure_transport_invalid_request');
  return result('azure_transport_error');
}

/** Classify and record one transport failure. The log line carries only the fixed diagnostic and the platform code. */
export function transportDiagnostic(error: unknown): TransportDiagnostic {
  const seen = classifyTransportFailure(error);
  logEvent('model_transport_failed', seen);
  return seen.diagnostic;
}
