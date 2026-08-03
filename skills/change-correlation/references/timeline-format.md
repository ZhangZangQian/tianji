# Timeline evidence format

| Timestamp (UTC) | Source | Observation | Relation |
| --- | --- | --- | --- |
| `2026-08-01T10:00:00Z` | change | rollout generation 42 | candidate change |
| `2026-08-01T10:03:00Z` | telemetry | error rate begins rising | temporal correlation |
| `2026-08-01T10:04:00Z` | Kubernetes Event | Pods fail readiness | corroboration or contradiction |

Use explicit UTC timestamps. Mark a relation as a hypothesis until independent corroboration exists.
