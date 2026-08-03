---
name: workload-health
description: Use when diagnosing workload health, restarts, availability degradation, or an alert that may be caused by Kubernetes workload behavior.
tools:
  - discover
  - resource_query
  - telemetry_query
  - change_query
required_evidence:
  - kubernetes-state
  - events
  - metrics
  - logs
stopping_conditions:
  - required evidence is unavailable after bounded queries
  - scope does not identify a workload and cluster
trigger_conditions:
  - workload health
  - why is checkout-api restarting
non_trigger_conditions:
  - change the deployment
  - perform remediation without diagnosis
final_report_fields:
  - verdict
  - evidence
  - gaps
  - next-step
prohibited_assumptions:
  - do not infer root cause from a single signal
  - do not invent cluster scope or missing evidence
---

# Workload health

Use this Skill for a failing, restarting, unavailable, or degraded Kubernetes workload. Do not use it for a requested change, a general capacity plan, or a request with no workload/cluster scope.

## Inputs and evidence

Require workload identity, cluster, namespace when applicable, and an incident time window. Collect this evidence in order:

1. Use `resource_query` for the workload, Pods, owner chain, conditions, and current Kubernetes state.
2. Use `resource_query` for namespace Events covering the incident window.
3. Use `telemetry_query` for relevant availability, restart, error, latency, saturation, or resource metrics.
4. Use `telemetry_query` for Loki logs from the affected workload and time window.

Use `discover` only to resolve available clusters or namespaces, and `change_query` only to corroborate a suspected recent change. Do not use `resource_change` or `shell_run` in this diagnostic Skill.

## Decision and stopping conditions

Do not propose a root cause until Kubernetes state, Events, relevant metrics, and logs are all present and mutually consistent. If a source is unavailable, the workload is not identified, or the time window cannot be bounded, stop after the bounded attempts and report an inconclusive result with the missing evidence. Temporal proximity to a change is a hypothesis, not a root cause.

## Required final report

Report a verdict (confirmed cause, hypothesis, or inconclusive), evidence with timestamps and source references, gaps or unavailable evidence, and a safe next diagnostic step. State requests separately from limits and actual usage; do not assume a restart means an OOM or a deployment caused it.
