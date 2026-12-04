# Deep D10/D11 Delta

This package is an exact-file overlay for the deep preview line. It is based on the frozen deep release `0b1d69be11e75e1a8163a4996c96334535cb3a62`. For each existing file, `manifest.json` records the expected release SHA256 and the replacement SHA256. Verify the expected hash before replacing; stop on mismatch. Three new files have `base_sha256: null` and must be added only if absent. This is not a full source tree and must not replace a live checkout wholesale.

## Included

- D10 manual report operations: append-only Maker response and independent follow-up, bound to the current run and actual finding set through `BusinessReviewEvent`; no finding, risk, resolution, email, or review-state mutation.
- D11 source recovery: preserve a valid same-value candidate locator from the exact parsing receipt, distinguish a verified page/quote without a BBox from missing source, and provide an explicit cached-only refresh path.
- Guarantee workbook columns for manual response/follow-up. Loan export is unchanged.
- Focused isolated tests.

## D11 Cached-Only Recovery

After the task is readable and no current execution is in flight, obtain the actual document ID for `CGT_GUARANTEE-01` from the authorized task detail response. Do not assume an ID. Submit one field-only cached refresh for `cgt_field_5`:

```http
POST /api/tasks/2026-0010/refresh-parsing?fields_only=true&cached_only=true&document_id=<actual-document-id>&field_keys=cgt_field_5
```

This uses the existing immutable parse receipt and same-document candidate list. It does not upload, OCR, call the SDK/model, alter the working value, or replace fields that are human edited or currently verified. It saves only the recovered source projection and parsing-current metadata. If the exact-value candidate/source is absent, mismatched, invalid, or superseded, the refresh leaves the field source unchanged. The selected same-value candidate's real page/BBox is copied verbatim; no coordinates are estimated.

The source update changes task input provenance. The old review run and findings are not rewritten, and the refresh endpoint does not start a review. Once the field-only execution reaches a terminal success and the refreshed task is read back, check that the value and verification/audit records are unchanged and the source now carries its original page/BBox. Only if the current saved report still contains the matching parse-quality finding, explicitly rerun that one finding:

```http
POST /api/tasks/2026-0010/business-review/run
Content-Type: application/json

{"finding_ids":["OCR_QUALITY__CGT_GUARANTEE-01__cgt_field_5"],"review_mode":"affected"}
```

This uses the existing finding-scoped review contract; it does not rerun the full case or OCR. If the current finding ID differs or is absent, stop and inspect the actual response rather than substituting a guessed ID. Do not perform the re-review if the cache-only refresh made no source change and the review is already current.

## Validation

- Frontend `npm run build`: passed. Existing warnings remain for the AssistantView mixed static/dynamic import and large bundle chunks.
- Backend `py_compile`: passed for changed Python modules.
- Isolated focused tests: `7 passed, 1 skipped`. The skipped test imports the real parsing pipeline and was skipped under the Python 3.12 test interpreter because Pillow is not installed there. Equivalent direct smoke checks of cached candidate projection and `apply_document` passed under the installed Python 3.13 environment with Pillow.
- No live QA refresh, review run, deployment, or database migration is included in this package.
