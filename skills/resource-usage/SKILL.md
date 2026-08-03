---
name: resource-usage
description: Use when investigating Kubernetes CPU or memory utilization, saturation, throttling, OOM kills, capacity pressure, or a suspected request and limit mismatch.
tools:
  - discover
  - resource_query
  - telemetry_query
required_evidence:
  - requests
  - limits
  - actual-usage
  - throttling
  - oom-evidence
stopping_conditions:
  - workload or time window cannot be identified
  - required telemetry or Kubernetes state is unavailable
trigger_conditions:
  - resource usage
  - is this pod CPU throttled
non_trigger_conditions:
  - increase limits now
  - apply resource changes without diagnosis
final_report_fields:
  - classification
  - evidence
  - gaps
  - next-step
prohibited_assumptions:
  - a limit is not actual usage
  - a restart is not proof of an OOM kill
---

# Resource usage

Use this Skill to diagnose Kubernetes CPU or memory pressure for a named workload in a bounded time window. Do not use it to change requests or limits, or to recommend a capacity value without the required measurements.

## Inputs and evidence

Require workload, cluster, namespace when relevant, and incident window. Use `resource_query` to collect declared CPU and memory **requests** and **limits**, Pod/container termination state, restart reason, and Events. Use `telemetry_query` for actual CPU/memory **usage**, CPU **throttling**, and working-set or RSS trends in the same window. `discover` may resolve scope only. Do not use `resource_change`, `change_query`, or `shell_run`.

## Classification and stopping conditions

Keep these categories separate:

- Requests: scheduler reservation, not a cap and not observed consumption.
- Limits: configured cap, not observed consumption.
- Actual usage: measured CPU or memory over the bounded window.
- Throttling: CPU cgroup pressure evidenced by throttled periods/time; high usage alone is insufficient.
- OOM evidence: container termination reason, kernel/Event evidence, or a trusted metric; a restart alone is insufficient.

Stop with an inconclusive report if the workload/window is unknown or any required state/telemetry source is unavailable after bounded queries. Never fill a missing category with an assumption.

## Required final report

Report classification, each evidence category with timestamps and source references, gaps, and a next diagnostic step. State whether the evidence supports throttling, OOM, ordinary high utilization, or none of these; do not make a change or claim approval is unnecessary.
