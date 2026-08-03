---
name: change-correlation
description: Use when investigating whether a deployment, configuration, infrastructure, or policy change correlates with an operational symptom in a bounded time window.
tools:
  - discover
  - resource_query
  - telemetry_query
  - change_query
required_evidence:
  - changes
  - telemetry
  - workload-state
stopping_conditions:
  - no bounded incident window is available
  - change records or corroborating evidence are unavailable
trigger_conditions:
  - change correlation
  - did a deploy cause the incident
non_trigger_conditions:
  - roll back production
  - apply a change without approval
final_report_fields:
  - hypothesis
  - corroboration
  - confidence
  - evidence
prohibited_assumptions:
  - temporal proximity is not causation
  - do not infer missing changes or telemetry
---

# Change correlation

Use this Skill when a question asks whether a known or suspected change explains an observed operational symptom. Do not use it to execute a rollback, edit a resource, or turn an unbounded anecdote into a causal claim.

## Inputs and evidence

Require a workload or service, cluster where applicable, and a bounded symptom window. First use `change_query` for candidate changes in and immediately before that window. Then use `telemetry_query` to establish symptom onset and shape, and `resource_query` to verify rollout generations, workload state, Events, and affected Pods. Use `discover` only to resolve available scope. Do not use `resource_change` or `shell_run`.

## Correlation standard

Label temporal proximity as a **hypothesis**. Promote it only when independent evidence corroborates it, such as an associated rollout generation, matching configuration diff, workload Event, or a metric/log signature that begins with the change. Conflicting timing, an unchanged workload generation, or an earlier symptom weakens the hypothesis. Stop and report inconclusive when the incident window, change history, or corroborating signal is unavailable.

## Required final report

Report the causal hypothesis, corroboration and contradictory evidence, confidence, ordered timestamps, source references, and missing evidence. The report must distinguish correlation from confirmed causation and must not recommend or execute a remediation.
