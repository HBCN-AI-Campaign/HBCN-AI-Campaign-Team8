# Assistant runtime

This is the independent Bun/OpenCode service used by the Python backend for assistant runs. It is not the browser UI and does not replace the separate RAG service or its optional machine-runtime adapter.

## Run

Install Bun 1.4.x, configure a server-side `.env` from `.env.example`, and set a strong `ASSISTANT_RUNTIME_TOKEN`. The backend must use the exact same token. Keep provider URL, model and API key in this service environment; never expose them with a `VITE_*` frontend variable.

```powershell
bun install --frozen-lockfile
bun run typecheck
bun test
bun run start
```

`package.json` and `bun.lock` are the dependency source of truth. `/health` indicates process health only; it does not prove model credentials, provider access, or business-answer quality. Use the backend readiness checks and an authorized end-to-end acceptance to verify those separately.
