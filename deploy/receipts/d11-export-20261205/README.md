# Deep D11 / export / report-operation delta

Base: publisher-confirmed deep release `a806ced9564b8daa9a7be5232cf47ab706b574e6`. This is an independent follow-up; it does not replace D10/D11 or demo-login packages.

- Cached field refresh validates keys using the task’s frozen rule definition (with the document receipt definition as the legacy fallback), then retains the existing scoped task definition through the worker path. It does not accept arbitrary keys or change stored values. For QA case 0010, retry only after this delta is applied, using the authorized current task/doc and `POST /api/tasks/{task_code}/refresh-parsing?fields_only=true&cached_only=true&document_id=73&field_keys=cgt_field_5`; the cached-only endpoint does not invoke OCR/SDK and does not rewrite the saved BusinessReviewRun.
- Guarantee export now passes the operation-record dictionaries returned by `list_operations` directly to the exporter; this fixes the `Operation.get` AttributeError and preserves the already-saved event.
- The material group feedback now displays the saved human response and explicit follow-up status/text once per group; empty values remain blank and no mail/report is synthesized.

Validation: focused component tests 2 passed; Python compile passed; isolated Python smoke passed the frozen field allowlist and route-to-workbook operation DTO/content path. The local Python installations lack the pytest/openpyxl combination, so run the included pytest regression tests in the publisher’s standard build environment. Full frontend build also remains with publisher for the combined batch. No live retry or deployment is included.
