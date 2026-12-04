/** Only the native loopback local-store ticket may be mapped through the unified portal. */
export function isLocalUploadTicket(host: URL): boolean {
  return host.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(host.hostname)
    && host.pathname === '/api/local-object-upload' && !host.search && !host.hash && !host.username && !host.password;
}
