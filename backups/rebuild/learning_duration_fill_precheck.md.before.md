# learning_duration_fill_precheck

## Task Signature
Assess data quality of p_cour_course_operation_log table, evaluate feasibility of filling {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} 0-duration learning records from progress table, define two pre-check SQL queries to prevent historical dirty value overflow issues.

## Input
{"summary":"Assess course operation log table quality and prepare to fill 1.84 million {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} 0-duration learning records from the user learning progress table","preconditions":["p_cour_course_operation_log table has 98.9% transmission integrity, {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical logs before 2025-07-29, contains abnormal duration values like 568 years","User learning progress table has 11.3 million valid rows covering 4264 courses","Historical jfjt and zgsh data repair cases show 0.2% abnormal learned_secs rows contribute over 98% of total duration"]}

## Rubric
{"name":"Learning duration fill precheck evaluation","description":"Verify the two pre-check queries run correctly and return valid results to confirm safe data filling","criteria":[{"name":"Coverage assessment query runs successfully","description":"The coverage check SQL returns hit/miss statistics for the 1.84 million {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records correctly","required":true,"weight":0.5},{"name":"Dirty value check query runs successfully","description":"The learned_secs distribution check SQL returns the percentage of total duration from values over 24h correctly","required":true,"weight":0.5}]}

## Evidence
This session completed full quality assessment of the course operation log table, identified existing data issues, calculated the scale of {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records to fill, and defined two necessary pre-check queries to avoid repeating the historical dirty value overflow problem that occurred in jfjt and zgsh repair tasks.

## Linked Experiences
- [validate_pre_patch_assessment_sql](../experiences/validate_pre_patch_assessment_sql.md)
- [diagnose_course_watch_duration_data_quality_issues](../experiences/diagnose_course_watch_duration_data_quality_issues.md)
- [etl_pipeline_duration_reconciliation](../experiences/etl_pipeline_duration_reconciliation.md)

# learning_duration_fill_precheck

## Task Signature
Assess data quality of p_cour_course_operation_log table, evaluate feasibility of filling {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} 0-duration learning records from progress table, define two pre-check SQL queries to prevent historical dirty value overflow issues.

## Input
{"summary":"Assess course operation log table quality and prepare to fill 1.84 million {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} 0-duration learning records from the user learning progress table","preconditions":["p_cour_course_operation_log table has 98.9% transmission integrity, {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical logs before 2025-07-29, contains abnormal duration values like 568 years","User learning progress table has 11.3 million valid rows covering 4264 courses","Historical jfjt and zgsh data repair cases show 0.2% abnormal learned_secs rows contribute over 98% of total duration"]}

## Rubric
{"name":"Learning duration fill precheck evaluation","description":"Verify the two pre-check queries run correctly and return valid results to confirm safe data filling","criteria":[{"name":"Coverage assessment query runs successfully","description":"The coverage check SQL returns hit/miss statistics for the 1.84 million {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records correctly","required":true,"weight":0.5},{"name":"Dirty value check query runs successfully","description":"The learned_secs distribution check SQL returns the percentage of total duration from values over 24h correctly","required":true,"weight":0.5}]}

## Evidence
This session completed full quality assessment of the course operation log table, identified existing data issues, calculated the scale of {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records to fill, and defined two necessary pre-check queries to avoid repeating the historical dirty value overflow problem that occurred in jfjt and zgsh repair tasks.

## Linked Experiences
- [validate_pre_patch_assessment_sql](../experiences/validate_pre_patch_assessment_sql.md)
- [diagnose_course_watch_duration_data_quality_issues](../experiences/diagnose_course_watch_duration_data_quality_issues.md)
- [etl_pipeline_duration_reconciliation](data_pipeline_duration_reconciliation.md)



<!-- MEMORY_FIELDS
{
  "case_name": "learning_duration_fill_precheck",
  "task_signature": "Assess data quality of p_cour_course_operation_log table, evaluate feasibility of filling {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} 0-duration learning records from progress table, define two pre-check SQL queries to prevent historical dirty value overflow issues.",
  "input": "{\"summary\":\"Assess course operation log table quality and prepare to fill 1.84 million {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} 0-duration learning records from the user learning progress table\",\"preconditions\":[\"p_cour_course_operation_log table has 98.9% transmission integrity, {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} historical logs before 2025-07-29, contains abnormal duration values like 568 years\",\"User learning progress table has 11.3 million valid rows covering 4264 courses\",\"Historical jfjt and zgsh data repair cases show 0.2% abnormal learned_secs rows contribute over 98% of total duration\"]}",
  "rubric": "{\"name\":\"Learning duration fill precheck evaluation\",\"description\":\"Verify the two pre-check queries run correctly and return valid results to confirm safe data filling\",\"criteria\":[{\"name\":\"Coverage assessment query runs successfully\",\"description\":\"The coverage check SQL returns hit/miss statistics for the 1.84 million {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records correctly\",\"required\":true,\"weight\":0.5},{\"name\":\"Dirty value check query runs successfully\",\"description\":\"The learned_secs distribution check SQL returns the percentage of total duration from values over 24h correctly\",\"required\":true,\"weight\":0.5}]}",
  "evidence": "This session completed full quality assessment of the course operation log table, identified existing data issues, calculated the scale of {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} records to fill, and defined two necessary pre-check queries to avoid repeating the historical dirty value overflow problem that occurred in jfjt and zgsh repair tasks.",
  "source_extraction_id": "71a9c54e15bf4b5eae4b5278e2a3664d",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/learning_duration_fill_precheck.md",
      "to_uri": "viking://user/alice/memories/trajectories/validate_patch_assessment_queries_20261103092012_6735f90d7c0ab1a5.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T09:46:32.663407+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/learning_duration_fill_precheck.md",
      "to_uri": "viking://user/alice/memories/experiences/validate_pre_patch_assessment_sql.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T09:46:32.663442+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/learning_duration_fill_precheck.md",
      "to_uri": "viking://user/alice/memories/experiences/课程学习时长数据全链路处理规范.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T09:46:32.663449+00:00"
    }
  ],
  "memory_type": "cases"
}
-->