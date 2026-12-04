# Light deployment 2026-12-05

Public URL: http://light.101.201.232.81.sslip.io/ .

Runtime artifact SHA-256: b05dc5f07c3c0ac3d3581b1225e3e5c92195d91ff5ee040d09eb72634dd773ff. Source-only closure supplement: 98f63a45ee472f8847d5163db69d0ffe09fdaa5b550bca5eff087eef74ea7d4a (four materials/uploads .ts files; runtime bundles unchanged). Base source archive commit fdfc7823577312906ad8d165993061f3c43447a7 retains baseline files absent from the freeze.

Two native backends are isolated: loan port 18331, PostgreSQL hbcn_light_loan / hbcn_business_light, runtime 18335; guarantee port 18332, database hsbc_light, Redis 16381, dedicated object directory. Portal 18334 serves /loan/ and /guarantee/ builds. Native runs in local mode with a loopback Origin, not HTTPS production mode. Seven systemd services are active. Public shell/assets/release and backend health were verified; two normal portal roles log into both authorities and read their lists. Loan formal rule migration contains 86 heads and enabled disbursement v1; guarantee placeholder sets in loan remain disabled.

Native document processing remains disabled until NER/privacy/model contracts are ready. Health and UI availability are not document review acceptance. Only the designated QA creates real test cases. No business test or credentials are stored in this branch.
