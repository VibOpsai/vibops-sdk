# Changelog

## [Unreleased]

### Added
- `vibops audit verify-export <file>` and `vibops audit verify-receipt <file>`: offline checks of a signed audit export and an intervention receipt — content integrity (`rows_digest` recomputed over the rows in hand), statement authenticity (Ed25519 against the instance's published key, `--public-key` as PEM, saved JSON or URL), third-party dating (the manifest's anchors against the rows and against `--witness`, the anchor events from your SIEM). Each check reports separately and says in words what it could not establish. Exit code 0/1/2.
- `vibops.verify` exposes the same checks as functions; `audit.public_key()` reads `GET /audit/public-key`.
- Optional extra `vibops[verify]` (cryptography) for the signature checks; digests and anchors are checked without it.

## [0.1.0] — 2026-08-18

### Added
- Initial release
- 27 resource namespaces: clusters, jobs, models, gateways, finops, agents, security, compliance, insights, auth, audit, anomalies, alerts, secrets, pipelines, tokens, notifications, policy, identities, orgs, metrics, triggers, eval, workloads, webhooks, gpu_health, reselling
- Async-first with sync wrapper
- Auto-retry with exponential backoff (429 with Retry-After, 502, 503)
- Typed exceptions (including ConflictError for 409)
- Typed response dataclasses: Cluster, Job, Budget, Insight
- Pagination support (list_all)
- SSE streaming (stream_logs)
- Per-request timeout support
- Configurable retry_statuses and event_hooks
- py.typed marker for PEP 561
