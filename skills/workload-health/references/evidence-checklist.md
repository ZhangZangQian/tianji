# Workload-health evidence checklist

| Evidence | Minimum useful detail |
| --- | --- |
| Kubernetes state | workload generation, Pod phase, conditions, restart count, node |
| Events | reason, count, first/last timestamp, involved object |
| Metrics | query, time window, value trend, affected labels |
| Logs | workload/container, time window, error excerpts, correlation IDs |

Missing evidence is reported as a gap; it is never silently replaced by an assumption.
