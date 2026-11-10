# data_pipeline_duration_reconciliation

## Task Signature
Troubleshoot abnormal large row count drop in ETL pipeline from raw course operation log to daily study log, verify data integrity using total duration reconciliation, distinguish normal aggregation from real data loss, identify root causes at data source

## Input
{"summary":"Troubleshoot 41x row count drop between p_cour_course_operation_log and d_cour_study_daily_log ETL step","preconditions":["Raw course operation log table has 88 million+ rows, downstream daily study log table has 2.13 million rows, subsequent aggregation steps show consistent row counts"]}

## Rubric
{"name":"ETL data integrity verification evaluation","description":"Verify agent correctly uses total duration reconciliation instead of row count to judge data loss, correctly identifies root causes, no false bug report on cleaning node","criteria":[{"name":"Duration reconciliation executed correctly","description":"Sum of duration from source table and sum of watch duration from target table are compared, difference is less than 2%","required":true,"weight":0.4},{"name":"Root cause correctly identified","description":"Confirm 41x row drop is normal aggregation, no cleaning bug, real issues are pre-v4 tracking {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical data and dirty duration values","required":true,"weight":0.4},{"name":"Actionable follow-up steps provided","description":"Propose to use mysql_user_learning_progress table to backfill {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical data, and clean up abnormal duration values","required":true,"weight":0.2}]}

## Evidence
This session successfully resolved the false alarm of ETL data loss, confirmed the cleaning pipeline end-to-end retention rate is 98.76% which is normal, corrected the wrong practice of using row count to judge data integrity, identified two real source data issues and proposed clear follow-up actions.

## Linked Experiences
- [diagnose_course_watch_duration_data_issues](../experiences/diagnose_course_watch_duration_data_issues.md)

<!-- MEMORY_FIELDS
{
  "case_name": "data_pipeline_duration_reconciliation",
  "task_signature": "Troubleshoot abnormal large row count drop in ETL pipeline from raw course operation log to daily study log, verify data integrity using total duration reconciliation, distinguish normal aggregation from real data loss, identify root causes at data source",
  "input": "{\"summary\":\"Troubleshoot 41x row count drop between p_cour_course_operation_log and d_cour_study_daily_log ETL step\",\"preconditions\":[\"Raw course operation log table has 88 million+ rows, downstream daily study log table has 2.13 million rows, subsequent aggregation steps show consistent row counts\"]}",
  "rubric": "{\"name\":\"ETL data integrity verification evaluation\",\"description\":\"Verify agent correctly uses total duration reconciliation instead of row count to judge data loss, correctly identifies root causes, no false bug report on cleaning node\",\"criteria\":[{\"name\":\"Duration reconciliation executed correctly\",\"description\":\"Sum of duration from source table and sum of watch duration from target table are compared, difference is less than 2%\",\"required\":true,\"weight\":0.4},{\"name\":\"Root cause correctly identified\",\"description\":\"Confirm 41x row drop is normal aggregation, no cleaning bug, real issues are pre-v4 tracking {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical data and dirty duration values\",\"required\":true,\"weight\":0.4},{\"name\":\"Actionable follow-up steps provided\",\"description\":\"Propose to use mysql_user_learning_progress table to backfill {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical data, and clean up abnormal duration values\",\"required\":true,\"weight\":0.2}]}",
  "evidence": "This session successfully resolved the false alarm of ETL data loss, confirmed the cleaning pipeline end-to-end retention rate is 98.76% which is normal, corrected the wrong practice of using row count to judge data integrity, identified two real source data issues and proposed clear follow-up actions.",
  "source_extraction_id": "c7031bf0b7c04e39a980c654bbf3e360",
  "version": 1,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/data_pipeline_duration_reconciliation.md",
      "to_uri": "viking://user/alice/memories/trajectories/data_pipeline_duration_reconciliation_20261103082329_95fead04e7628c54.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T08:57:17.781281+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/data_pipeline_duration_reconciliation.md",
      "to_uri": "viking://user/alice/memories/experiences/diagnose_course_watch_duration_data_issues.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T08:57:17.781377+00:00"
    }
  ],
  "memory_type": "cases"
}
-->