# zgsh_learning_duration_outlier_cleanup

## Task Signature
Run 3 diagnostic SQLs to identify abnormal watch duration outliers for zgsh tenant, execute 3-table linked cleanup, adjust threshold to ensure all >24h duration rows are zeroed before proceeding to {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} value remediation.

## Input
{"summary":"Diagnose and clean all abnormal watch duration outliers for zgsh tenant learning tables before running {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} duration fill scripts","preconditions":["DolphinScheduler SaasSql task environment available, zgsh tenant learning tables accessible, {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/_A0fnSbo}} total watch duration is 16.08 hundred million minutes with 94.24% contributed by 0.5% of rows"]}

## Rubric
{"name":"zgsh learning duration outlier cleanup evaluation","description":"Verify all abnormal duration rows over 24 hours are zeroed correctly across 3 tables, no inconsistency between tables, no valid data is overwritten","criteria":[{"name":"Diagnostic queries return correct results","description":"3 diagnostic SQLs execute successfully, confirm outlier distribution, bucket distribution, and key metrics (pct_minutes_normal=5.76%)","required":true,"weight":0.3},{"name":"3-table cleanup executes successfully","description":"All 3 tables (d_cour_study_daily_log, d_repo_user_course_day_log, d_repo_usr_course_learn_info_wash) are updated with correct row counts, no runtime errors","required":true,"weight":0.35},{"name":"All >24h rows are zeroed","description":"After threshold adjustment, no rows with watch duration >1440 minutes remain in any of the 3 tables, total duration drops to ~90 million minutes, no table inconsistency","required":true,"weight":0.35}]}

## Evidence
This session completed full outlier diagnosis for zgsh tenant learning duration, confirmed 0.5% of rows contributed 94.24% of total duration, executed 3-table linked cleanup, identified the threshold mismatch issue for the summary table, defined the supplementary update to clear remaining 6504 rows, ensuring all outliers are zeroed before {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} value remediation.

## Linked Experiences
- [course_learning_duration_outlier_cleanup](../experiences/course_learning_duration_outlier_cleanup.md)

# zgsh_learning_duration_outlier_cleanup

## Task Signature
Run 3 diagnostic SQLs to identify abnormal watch duration outliers for zgsh tenant, execute 3-table linked cleanup, adjust threshold to ensure all >24h duration rows are zeroed before proceeding to {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} value remediation.

## Input
{"summary":"Diagnose and clean all abnormal watch duration outliers for zgsh tenant learning tables before running {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} duration fill scripts","preconditions":["DolphinScheduler SaasSql task environment available, zgsh tenant learning tables accessible, {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/_A0fnSbo}} total watch duration is 16.08 hundred million minutes with 94.24% contributed by 0.5% of rows"]}

## Rubric
{"name":"zgsh learning duration outlier cleanup evaluation","description":"Verify all abnormal duration rows over 24 hours are zeroed correctly across 3 tables, no inconsistency between tables, no valid data is overwritten","criteria":[{"name":"Diagnostic queries return correct results","description":"3 diagnostic SQLs execute successfully, confirm outlier distribution, bucket distribution, and key metrics (pct_minutes_normal=5.76%)","required":true,"weight":0.3},{"name":"3-table cleanup executes successfully","description":"All 3 tables (d_cour_study_daily_log, d_repo_user_course_day_log, d_repo_usr_course_learn_info_wash) are updated with correct row counts, no runtime errors","required":true,"weight":0.35},{"name":"All >24h rows are zeroed","description":"After threshold adjustment, no rows with watch duration >1440 minutes remain in any of the 3 tables, total duration drops to ~90 million minutes, no table inconsistency","required":true,"weight":0.35}]}

## Evidence
This session completed full outlier diagnosis for zgsh tenant learning duration, confirmed 0.5% of rows contributed 94.24% of total duration, executed 3-table linked cleanup, identified the threshold mismatch issue for the summary table, defined the supplementary update to clear remaining 6504 rows, ensuring all outliers are zeroed before {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} value remediation.

## Linked Experiences
- [course_learning_duration_outlier_cleanup](zgsh_learning_duration_outlier_cleanup.md)



<!-- MEMORY_FIELDS
{
  "case_name": "zgsh_learning_duration_outlier_cleanup",
  "task_signature": "Run 3 diagnostic SQLs to identify abnormal watch duration outliers for zgsh tenant, execute 3-table linked cleanup, adjust threshold to ensure all >24h duration rows are zeroed before proceeding to {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} value remediation.",
  "input": "{\"summary\":\"Diagnose and clean all abnormal watch duration outliers for zgsh tenant learning tables before running {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} duration fill scripts\",\"preconditions\":[\"DolphinScheduler SaasSql task environment available, zgsh tenant learning tables accessible, {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/_A0fnSbo}} total watch duration is 16.08 hundred million minutes with 94.24% contributed by 0.5% of rows\"]}",
  "rubric": "{\"name\":\"zgsh learning duration outlier cleanup evaluation\",\"description\":\"Verify all abnormal duration rows over 24 hours are zeroed correctly across 3 tables, no inconsistency between tables, no valid data is overwritten\",\"criteria\":[{\"name\":\"Diagnostic queries return correct results\",\"description\":\"3 diagnostic SQLs execute successfully, confirm outlier distribution, bucket distribution, and key metrics (pct_minutes_normal=5.76%)\",\"required\":true,\"weight\":0.3},{\"name\":\"3-table cleanup executes successfully\",\"description\":\"All 3 tables (d_cour_study_daily_log, d_repo_user_course_day_log, d_repo_usr_course_learn_info_wash) are updated with correct row counts, no runtime errors\",\"required\":true,\"weight\":0.35},{\"name\":\"All >24h rows are zeroed\",\"description\":\"After threshold adjustment, no rows with watch duration >1440 minutes remain in any of the 3 tables, total duration drops to ~90 million minutes, no table inconsistency\",\"required\":true,\"weight\":0.35}]}",
  "evidence": "This session completed full outlier diagnosis for zgsh tenant learning duration, confirmed 0.5% of rows contributed 94.24% of total duration, executed 3-table linked cleanup, identified the threshold mismatch issue for the summary table, defined the supplementary update to clear remaining 6504 rows, ensuring all outliers are zeroed before {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} value remediation.",
  "source_extraction_id": "79f219735f38456dbd29618800e6efba",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_learning_duration_outlier_cleanup.md",
      "to_uri": "viking://user/alice/memories/trajectories/course_learning_duration_outlier_cleanup_20261103140138_13e6289aed409a77.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T01:32:42.415440+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_learning_duration_outlier_cleanup.md",
      "to_uri": "viking://user/alice/memories/experiences/课程学习时长数据全链路处理规范.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T01:32:42.415476+00:00"
    }
  ],
  "memory_type": "cases"
}
-->