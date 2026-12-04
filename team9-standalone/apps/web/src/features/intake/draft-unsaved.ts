/** Touches on a saved draft can intentionally override a concurrent suggestion.
 * On an untouched server draft there is no such merge to save: restoring all
 * initial values must not leave a new empty form marked as unsaved. */
export function draftHasUnsavedValues(valuesChanged: boolean, hasDraft: boolean, touchedCount: number) {
  return valuesChanged || (hasDraft && touchedCount > 0);
}

export function draftNeedsLeaveProtection(dirty: boolean, attachmentsBlocked: boolean, queuedFiles: number, busy: boolean, processing: boolean, submitting: boolean) {
  return dirty || attachmentsBlocked || queuedFiles > 0 || busy || processing || submitting;
}
