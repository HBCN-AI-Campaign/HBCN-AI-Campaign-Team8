# Team9 NER product prerequisite delta

This exact product prerequisite is separate from both the NER candidate model package and the provider delta. Apply it to the published native subtree `f50e2f19785b452d91ad90323b734a09e64f956c` (Team9 subtree under `team9-standalone`) before enabling the NER candidate. Its `inference.ts` is SHA-256 `7a84fb853bb147f23afa0326860ac304a5eafd473e350e7bc8f1e3cf99680b10` before this patch.

Base: published Team9 native subtree at full source commit `f50e2f19785b452d91ad90323b734a09e64f956c` (`origin/codex/light-release-20261205`). The base `inference.ts` SHA-256 is `7a84fb853bb147f23afa0326860ac304a5eafd473e350e7bc8f1e3cf99680b10`. This is the minimal product part of the `ba9fc96` NER coverage contract; no model service files are included.

Included product file:

- `packages/server/src/infrastructure/integrations/inference.ts`

The change accepts the NER response `coverage` object (`requested`, `supported`, `unsupported`), preserves it in the validated response, adds `allowPartialCoverage` as an explicit call option, and fails closed with `ner_coverage_incomplete` when unsupported labels are returned unless the caller explicitly opts into partial inspection. Span validation remains required when spans are requested.

The included contract test uses a mocked local response only; it never calls a model or uploads a document:

- `test/ner-client-coverage.test.ts`

Run after applying to a clean checkout:

```
pnpm exec tsx --test test/ner-client-coverage.test.ts
pnpm typecheck
```

Clean subtree verification was performed from published source commit `f50e2f19785b452d91ad90323b734a09e64f956c`: the two mocked NER client tests passed 2/2 and `tsc --noEmit` passed. The first `pnpm` attempt was intentionally not counted because pnpm refused a cross-root junctioned `node_modules`; it did not modify the clean source.

The publisher's separate Linux candidate smoke later passed health 200, unauthorized 401, authorized 825-character overlap/suffix entity extraction, Unicode codepoint slicing and deduplication under `MemoryMax=1800M`, with sampled child peak `1420764 KiB` (about 1.355 GiB). The service was stopped after the probe. Transformers emitted a model-type compatibility warning and the tokenizer emitted an incorrect-regex warning. Those warnings are a real semantic risk for multilingual/Chinese recall and do not invalidate the offset slicing check; they also mean the model is not certified for sensitive processing. Do not hide or downgrade these warnings.

This delta does not contain the Python/ONNX service or model. Install the separate NER candidate package only after this product interface is present. It does not claim NER, DocumentCloud, or sensitive processing is enabled.
