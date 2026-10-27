export class AssistantRequestError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
    this.name = 'AssistantRequestError'
  }
}

export function isUnavailableAssistantSession(error: unknown): boolean {
  return error instanceof AssistantRequestError && (error.status === 403 || error.status === 404)
}
