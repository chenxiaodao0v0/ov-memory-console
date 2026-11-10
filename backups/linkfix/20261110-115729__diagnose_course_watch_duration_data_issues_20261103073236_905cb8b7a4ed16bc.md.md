# diagnose_course_watch_duration_data_issues
- Domain: Data warehouse ETL pipeline, user course learning statistics
- Trigger: User finds that a large number of users marked as passed courses have zero watch duration in the aggregated learning table, and total watch duration is dominated by extremely large abnormal values
- Operation Intent:
- Family: read_verify_only
- Primary object: User course learning info wash table and its full upstream ETL data flow chain
- Target object/lifecycle: Complete verified root cause conclusion for {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} duration and abnormal duration value issues
- Preconditions:
1. Access to the DolphinScheduler task logs for the target tenant's data warehouse tasks
2. Access permissions to all related tables in the data warehouse including raw operation logs, intermediate daily log tables, and final aggregated tables
3. Access to the source code of the PassBy enumeration definition in the business service to confirm the pass rule logic
- Immutable Object Boundary:
- The PassBy enum is a bitmask flag type, not a single value enumeration, so the judgment of whether a course requires learning duration must use bitwise AND operation with 1, not equality check
- The v4 course watch埋point上线时间 is a fixed global timestamp, all learning behavior before that timestamp has no corresponding raw operation log records
- Procedure:
1. First run the health check SQL on the aggregated learning table to get the basic distribution of total rows, null/zero duration rows, and passed users with no duration, get the initial verdict
2. Verify the existence of required fields in the course metadata table, and perform syntax validation on the two follow-up fine-grained check SQL queries
3. Run the first fine-grained SQL to split the passed no-duration rows by course pass_by type, course type, and exam enable status
4. Run the second fine-grained SQL to check the distribution of non-zero duration values, calculate the proportion of total duration contributed by outlier rows
5. Search the business service source code to get the authoritative definition of the PassBy enumeration, correct the judgment logic for courses that require mandatory watch duration
6. Run the full data flow comparison SQL to compare the total row count of valid duration records across every step of the ETL chain from raw logs to final aggregated table, confirm the earliest timestamp of raw operation logs
7. Run the total duration comparison SQL across all ETL steps to distinguish between normal aggregation and actual data loss, and confirm if there are entire courses {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} from intermediate tables
- Write Field Provenance:
- All diagnosis metrics: Fresh query results from the corresponding data warehouse tables, source code read results
- Anti-patterns:
- Directly use the total count of passed users with no duration as the number of rows that need to be supplemented, without distinguishing between courses that do not require learning duration and courses that do
- Treat PassBy as a normal single-value enumeration and use equality check to judge mandatory learning courses, leading to wrong count of real {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} rows
- Only compare row counts across ETL steps to judge data loss, without comparing total duration which is more accurate for aggregation scenarios
- Applicability Boundary:
- This diagnosis process applies to tenants that have migrated from v3 learning system to v4 system, and have large scale {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} watch duration and abnormal outlier duration issues
- This process applies to scenarios where the data warehouse ETL pipeline for user course learning statistics has been deployed according to official operation manual but still has data quality issues
- Negative Applicability:
- This process does not apply to new tenants that are created after v4 system goes online, with no v3 historical learning data
- This process does not apply to scenarios where the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} duration issue is caused by simple task execution failure rather than structural pipeline defects
- Result: The full root cause of the two data quality issues is confirmed, including v4埋point historical data gap, ETL initialization script design defect, and unvalidated dirty duration values from client side埋point, all of which are product-level systemic defects not covered by the official operation manual
- Evidence: The full multi-step verification process completed successfully, all root causes are confirmed by cross-checking data from every ETL step and business source code, the same set of defects has been verified on another similar tenant before

<!-- MEMORY_FIELDS
{
  "trajectory_name": "diagnose_course_watch_duration_data_issues",
  "outcome": "success",
  "task_query": "Diagnose the root cause of {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} watch duration for users who have passed courses and abnormal extremely large duration values in the user course learning info wash table, verify the full data flow from raw course operation logs to the final aggregated report table, and identify which ETL step the data loss or value pollution occurs at.",
  "retrieval_anchor": "Stage: after full multi-step data verification; Boundary: after confirming the full data flow gap between raw operation logs and aggregated learning table; Capability: diagnose {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} and abnormal course watch duration data across the full ETL pipeline; Target: user course learning info wash table and upstream ETL data flow.",
  "case_name": "learning_duration_data_troubleshoot",
  "case_uris": [
    "viking://user/alice/memories/cases/learning_duration_data_troubleshoot.md"
  ],
  "source_archive_uri": "viking://user/alice/sessions/dsh-session-31dda046-a823-4efa-807b-20647acca437/history/archive_001",
  "version": 3,
  "backlinks": [
    {
      "from_uri": "viking://user/alice/memories/experiences/diagnose_course_watch_duration_data_issues.md",
      "to_uri": "viking://user/alice/memories/trajectories/diagnose_course_watch_duration_data_issues_20261103073236_905cb8b7a4ed16bc.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T08:25:02.564614+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/learning_duration_data_troubleshoot.md",
      "to_uri": "viking://user/alice/memories/trajectories/diagnose_course_watch_duration_data_issues_20261103073236_905cb8b7a4ed16bc.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T08:25:02.971039+00:00"
    }
  ],
  "memory_type": "trajectories"
}
-->