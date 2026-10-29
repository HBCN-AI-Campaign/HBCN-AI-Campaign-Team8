/** Upload identity also works on HTTP deployments, where randomUUID is unavailable. */
export function createUploadId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
}
