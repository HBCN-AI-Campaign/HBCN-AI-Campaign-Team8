# Deep demo role login delta

Apply to the publisher-confirmed deep release commit `e1f9a17b3ffe4edba66b735b3f30fc1c541a8357`. Backend exposes `POST /api/auth/demo-prefill` only when enabled and the exact configured Origin matches. It returns one explicitly configured, active demo account only when the stored role matches `operator` or `reviewer`; the frontend prefills the visible fields and then calls the existing login API for the ordinary token. No production credentials or credential values are included here.

Private server environment keys (publisher-managed): `DEMO_LOGIN_PREFILL_ENABLED`, `DEMO_LOGIN_PREFILL_ORIGIN`, `DEMO_LOGIN_MAKER_USERNAME`, `DEMO_LOGIN_MAKER_PASSWORD`, `DEMO_LOGIN_CHECKER_USERNAME`, `DEMO_LOGIN_CHECKER_PASSWORD`. Use only the dedicated QA demo identities. Frontend gate is `VITE_DEMO_LOGIN_SHORTCUTS=true`; this is a boolean and contains no credentials. Exact preview origin was supplied to the publisher privately.

Files: `code/backend/app/routers/auth.py`; `code/frontend/src/views/LoginView.tsx`; new isolated test `code/frontend/tests/login-demo-shortcut.test.tsx`.

Validation: the two role-specific component tests passed; `auth.py` py_compile passed; TypeScript and Vite production build completed in 41.39s with existing chunk/dynamic-import warnings. No live login, server activation, business data change, model, OCR or deployment is included.
