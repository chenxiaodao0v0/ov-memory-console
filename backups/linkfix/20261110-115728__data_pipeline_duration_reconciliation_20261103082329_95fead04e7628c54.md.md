# data_pipeline_duration_reconciliation
- Domain: ETL data pipeline troubleshooting for course learning log data
- Trigger: User finds an extremely large row count drop between two adjacent tables in the course log ETL pipeline and wants to confirm if there is data loss.
- Operation Intent:
  - Family: read_verify_only
  - Primary object: course operation log ETL pipeline data integrity
  - Target object/lifecycle: Confirm whether the ETL step has real data loss, distinguish normal aggregation from real bug, locate root cause.
- Preconditions:
  1. The row counts of all tables in the ETL pipeline are available, and subsequent aggregation steps show consistent row counts.
  2. Both source raw operation log table and target daily study log table have duration related fields that can be summed.
- Immutable Object Boundary:
  - Do not use row count difference alone to judge data loss, must not skip total duration reconciliation step.
  - The aggregation rule of the target table (group by course, version, user, date) must be confirmed before making any conclusion.
- Procedure:
  1. First compare the total non-zero valid duration sum of the source raw operation log table and the target daily study log table, calculate the retention rate.
  2. Check the total duration retention rate of all subsequent downstream steps in the pipeline to confirm end-to-end retention.
  3. If the end-to-end duration retention rate is close to 100% (small difference is normal aggregation loss), confirm the row count drop is only caused by normal aggregation, no real data loss in ETL.
  4. Check the earliest timestamp of the source log table, confirm the tracking launch time, to identify if {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical data is caused by source data absence before tracking went online.
  5. Locate remaining issues to source data {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} or source dirty data, not ETL code bug.
- Write Field Provenance:
  - Duration sum field: fresh SQL query result from production tables
  - Tracking launch time: confirmed from log earliest timestamp and business historical record
- Anti-patterns:
  - Do not directly judge data loss only by row count difference, which will lead to wrong conclusion.
  - Do not modify ETL code before finishing total duration reconciliation, which will waste effort on non-existent bugs.
- Applicability Boundary:
  - This memory applies to troubleshooting large row count drop in ETL pipelines that process time-series user operation logs with aggregation rules.
  - This memory does not apply to ETL steps that do not have duration or equivalent measurable numeric fields that can be summed for reconciliation.
- Negative Applicability:
  - Do not use this memory for scenarios where the target table does not have aggregation rules that merge multiple source rows into one target row.
  - Do not apply this memory when the source table has no valid measurable numeric fields that can be used for total amount reconciliation.
- Result: The large row count drop is confirmed to be normal aggregation, no real data loss in ETL pipeline, the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical data and abnormal large duration values are both source side issues.
- Evidence: The total duration retention rate of the whole pipeline is close to 99%, which is within normal acceptable range, the root cause is correctly located at source data side.

<!-- MEMORY_FIELDS
{
  "trajectory_name": "data_pipeline_duration_reconciliation",
  "outcome": "success",
  "task_query": "Troubleshoot the abnormal large row count drop in the ETL pipeline step from raw course operation log table to daily study log table, verify if the data loss is real or just normal aggregation, identify the root cause of the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} data, and confirm the integrity of the entire downstream data processing chain.",
  "retrieval_anchor": "Stage: after_read; Boundary: after verifying total duration of source and target tables; Capability: guide ETL data integrity check and root cause identification for course log pipeline; Target: course operation log ETL pipeline data integrity.",
  "case_uris": [
    "viking://user/alice/memories/cases/data_pipeline_duration_reconciliation.md"
  ],
  "source_archive_uri": "viking://user/alice/sessions/dsh-session-31dda046-a823-4efa-807b-20647acca437/history/archive_002",
  "version": 3,
  "backlinks": [
    {
      "from_uri": "viking://user/alice/memories/experiences/diagnose_course_watch_duration_data_issues.md",
      "to_uri": "viking://user/alice/memories/trajectories/data_pipeline_duration_reconciliation_20261103082329_95fead04e7628c54.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T08:57:16.098226+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/data_pipeline_duration_reconciliation.md",
      "to_uri": "viking://user/alice/memories/trajectories/data_pipeline_duration_reconciliation_20261103082329_95fead04e7628c54.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T08:57:17.781281+00:00"
    }
  ],
  "memory_type": "trajectories"
}
-->