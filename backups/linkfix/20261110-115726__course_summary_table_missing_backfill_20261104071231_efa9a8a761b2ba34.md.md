# course_summary_table_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill
- Domain: Data warehouse ETL, course learning data pipeline troubleshooting
- Trigger: User finds that newly created courses have no corresponding summary records in the course learning summary table, even though upstream open objects, access snapshot and detail learning records all exist
- Operation Intent:
- Family: create_new_object
- Primary object: d_repo_course_learn_info_wash {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} summary records for target courses
- Target object/lifecycle: Generate complete, caliber-aligned summary rows for target {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} courses, fully aligned with corresponding detail table data
- Preconditions:
1. Target courses are confirmed to exist and be published in the base course table
2. Full-layer diagnostic query confirms that upstream open object, L1 access snapshot, L2 detail learning table all have valid data for target courses, only L3 summary table has zero rows
3. The official online incremental script for the summary table has been read to get the exact calculation caliber and filter conditions
- Immutable Object Boundary:
- All calculation fields, filter conditions, grouping rules must be exactly consistent with the official online incremental script, no custom modification
- The primary key constraint (course_id, tenant_id, org_id) of the summary table must not be broken
- Procedure:
1. Write a 5-layer full-link diagnostic SQL that checks upstream open object, L1 access snapshot, L2 detail table, L3 summary table, and automatically outputs the breakpoint verdict
2. Use sqlglot to parse and validate the diagnostic SQL to confirm it is read-only and has no syntax errors
3. Write a pre-execution impact check query to count the number of courses that have detail records but no summary records in the target tenant, to distinguish between individual {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} courses and systemic workflow failure
4. Write the idempotent backfill SQL using the exact same caliber as the online incremental script, with on conflict + is distinct from guard to support repeated execution without side effects
5. Write a post-execution verification query to confirm that the backfilled summary rows are fully aligned with the corresponding detail table data
6. Use sqlglot and custom validation script to check the full backfill script for syntax errors, type risks, filter consistency, and on conflict rule correctness
- Write Field Provenance:
- All summary calculation fields: Exact copy from the official online incremental script, no custom calculation
- Anti-patterns:
- Do not directly run backfill without first checking the impact scope, which may miss systemic workflow scheduling issues
- Do not use different calculation caliber from the online incremental script, which will cause data inconsistency between backfilled rows and normally generated rows
- Do not add custom insert statements without idempotent guard, which may cause duplicate data or data overwrite
- Applicability Boundary:
- This memory applies when the course learning summary table is {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records for courses whose detail table update time is outside the 30-minute incremental trigger window
- This memory applies when the target tenant has valid data in upstream layers and only the L3 summary table is {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records
- Negative Applicability:
- Do not use this memory when the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records are caused by upstream data {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} (no open object configuration, no L1 snapshot, no L2 detail data)
- Do not use this memory when the entire tenant's summary table is completely empty, which indicates the incremental workflow is not running at all and needs workflow troubleshooting instead of direct backfill
- Result: The full diagnostic SQL and validated idempotent backfill script with pre-check and post-verification steps are generated, root cause of {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records (30-minute incremental trigger window too narrow) is confirmed
- Evidence: The session completed full-layer breakpoint diagnosis for test courses, confirmed the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} summary records, read the online incremental script to get exact caliber, wrote and fully validated the backfill script, no execution errors occurred.

<!-- MEMORY_FIELDS
{
  "trajectory_name": "course_summary_table_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill",
  "outcome": "success",
  "task_query": "Diagnose why two newly created courses in the target tenant have no corresponding records in the d_repo_course_learn_info_wash summary table, locate the broken layer across the 5-layer data pipeline from upstream open object configuration to final summary table, then write a production-safe, idempotent backfill script that matches the exact online incremental script caliber, validate the script syntax and logic, and include pre-execution impact check and post-execution verification steps.",
  "retrieval_anchor": "Stage: after_verification; Boundary: confirmed that target courses have valid upstream open objects, L1 snapshot, L2 detail rows but zero L3 summary rows; Capability: diagnose multi-layer course data pipeline breakpoints, generate idempotent summary table backfill script aligned with online caliber; Target: d_repo_course_learn_info_wash {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records for courses outside the 30-minute incremental trigger window.",
  "case_name": "dsh_course_summary_missed_trigger_backfill",
  "case_uris": [
    "viking://user/alice/memories/cases/dsh_course_summary_missed_trigger_backfill.md"
  ],
  "source_archive_uri": "viking://user/alice/sessions/dsh-session-0410e7fd-73f3-4104-a00e-a2c75686f304/history/archive_012",
  "version": 3,
  "backlinks": [
    {
      "from_uri": "viking://user/alice/memories/experiences/course_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_summary_five_layer_diagnosis.md",
      "to_uri": "viking://user/alice/memories/trajectories/course_summary_table_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill_20261104071231_efa9a8a761b2ba34.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T07:32:48.884335+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/experiences/course_summary_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill.md",
      "to_uri": "viking://user/alice/memories/trajectories/course_summary_table_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill_20261104071231_efa9a8a761b2ba34.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T07:32:48.884366+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/dsh_course_summary_missed_trigger_backfill.md",
      "to_uri": "viking://user/alice/memories/trajectories/course_summary_table_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}}_backfill_20261104071231_efa9a8a761b2ba34.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T07:32:49.688515+00:00"
    }
  ],
  "memory_type": "trajectories"
}
-->