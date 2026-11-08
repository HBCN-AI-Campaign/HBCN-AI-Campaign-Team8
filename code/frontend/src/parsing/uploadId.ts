/** Upload identity also works on HTTP deployments, where randomUUID is unavailable. */
import { randomId } from '@/utils'

export function createUploadId(): string {
  return randomId()
}
