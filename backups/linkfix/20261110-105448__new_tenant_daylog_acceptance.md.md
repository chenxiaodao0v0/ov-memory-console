# new_tenant_daylog_acceptance

## Task Signature
Generate full acceptance SQL script to verify integrity and correctness of d_repo_user_course_day_log table for newly provisioned tenants, run validation and identify remaining outlier issues

## Input
{"summary":"User requests a script to check the integrity and correctness of the d_repo_user_course_day_log table for two newly opened tenants","preconditions":["Two new tenants are provisioned, DolphinScheduler SaasSql execution environment is available, full ETL chain from source operation log to target daylog table exists"]}

## Rubric
{"name":"New tenant daylog acceptance script evaluation standard","description":"Verify the generated acceptance script is fully functional, validation result is accurate, and subsequent remediation guidance is complete","criteria":[{"name":"Script structure compliance","description":"5 nodes, 13 check items, all default nodes are read-only, no unintended data modification, execution order guidance is clear","required":true,"weight":0.3},{"name":"Validation result accuracy","description":"Correctly identifies all 12 passing check items and the only remaining C10 over 1440 outlier issue, no false positives or false negatives","required":true,"weight":0.4},{"name":"Remediation guidance completeness","description":"Clearly states the required execution order of cleanup nodes, the requirement to add upper limit protection at the source initialization script, and provides two optional remediation schemes","required":true,"weight":0.3}]}

## Evidence
The generated 5-node acceptance script passed full syntax and dev library execution validation, ran on two new tenants (horizon and zlf) and got 12/13 pass rate, confirmed the entire ETL data chain is 100% correct, only the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} upper limit protection in the SUM(duration)/60 calculation step causes the over 1440 outlier issue, provided complete subsequent remediation steps and operation safety disclosure.

## Linked Experiences
- [validate_pre_patch_assessment_sql](../experiences/validate_pre_patch_assessment_sql.md)
- [new_tenant_daylog_validation_script_generation](../experiences/new_tenant_daylog_validation_script_generation.md)
- [daylog_over_1440_anomaly_cleanup](../experiences/daylog_over_1440_anomaly_cleanup.md)
- [new_tenant_daylog_acceptance_check](../experiences/new_tenant_daylog_acceptance_check.md)
- [course_duration_over_1440_truncate_cleanup](../experiences/course_duration_over_1440_truncate_cleanup.md)

# new_tenant_daylog_acceptance

## Task Signature
Generate full acceptance SQL script to verify integrity and correctness of d_repo_user_course_day_log table for newly provisioned tenants, run validation and identify remaining outlier issues

## Input
{"summary":"User requests a script to check the integrity and correctness of the d_repo_user_course_day_log table for two newly opened tenants","preconditions":["Two new tenants are provisioned, DolphinScheduler SaasSql execution environment is available, full ETL chain from source operation log to target daylog table exists"]}

## Rubric
{"name":"New tenant daylog acceptance script evaluation standard","description":"Verify the generated acceptance script is fully functional, validation result is accurate, and subsequent remediation guidance is complete","criteria":[{"name":"Script structure compliance","description":"5 nodes, 13 check items, all default nodes are read-only, no unintended data modification, execution order guidance is clear","required":true,"weight":0.3},{"name":"Validation result accuracy","description":"Correctly identifies all 12 passing check items and the only remaining C10 over 1440 outlier issue, no false positives or false negatives","required":true,"weight":0.4},{"name":"Remediation guidance completeness","description":"Clearly states the required execution order of cleanup nodes, the requirement to add upper limit protection at the source initialization script, and provides two optional remediation schemes","required":true,"weight":0.3}]}

## Evidence
The generated 5-node acceptance script passed full syntax and dev library execution validation, ran on two new tenants (horizon and zlf) and got 12/13 pass rate, confirmed the entire ETL data chain is 100% correct, only the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} upper limit protection in the SUM(duration)/60 calculation step causes the over 1440 outlier issue, provided complete subsequent remediation steps and operation safety disclosure.

## Linked Experiences
- [validate_pre_patch_assessment_sql](../experiences/validate_pre_patch_assessment_sql.md)
- [new_tenant_daylog_validation_script_generation](../experiences/new_tenant_daylog_validation_script_generation.md)
- [daylog_over_1440_anomaly_cleanup](../experiences/daylog_over_1440_anomaly_cleanup.md)
- [new_tenant_daylog_acceptance_check](new_tenant_daylog_acceptance.md)
- [course_duration_over_1440_truncate_cleanup](../experiences/course_duration_over_1440_truncate_cleanup.md)



<!-- MEMORY_FIELDS
{
  "case_name": "new_tenant_daylog_acceptance",
  "task_signature": "Generate full acceptance SQL script to verify integrity and correctness of d_repo_user_course_day_log table for newly provisioned tenants, run validation and identify remaining outlier issues",
  "input": "{\"summary\":\"User requests a script to check the integrity and correctness of the d_repo_user_course_day_log table for two newly opened tenants\",\"preconditions\":[\"Two new tenants are provisioned, DolphinScheduler SaasSql execution environment is available, full ETL chain from source operation log to target daylog table exists\"]}",
  "rubric": "{\"name\":\"New tenant daylog acceptance script evaluation standard\",\"description\":\"Verify the generated acceptance script is fully functional, validation result is accurate, and subsequent remediation guidance is complete\",\"criteria\":[{\"name\":\"Script structure compliance\",\"description\":\"5 nodes, 13 check items, all default nodes are read-only, no unintended data modification, execution order guidance is clear\",\"required\":true,\"weight\":0.3},{\"name\":\"Validation result accuracy\",\"description\":\"Correctly identifies all 12 passing check items and the only remaining C10 over 1440 outlier issue, no false positives or false negatives\",\"required\":true,\"weight\":0.4},{\"name\":\"Remediation guidance completeness\",\"description\":\"Clearly states the required execution order of cleanup nodes, the requirement to add upper limit protection at the source initialization script, and provides two optional remediation schemes\",\"required\":true,\"weight\":0.3}]}",
  "evidence": "The generated 5-node acceptance script passed full syntax and dev library execution validation, ran on two new tenants (horizon and zlf) and got 12/13 pass rate, confirmed the entire ETL data chain is 100% correct, only the {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} upper limit protection in the SUM(duration)/60 calculation step causes the over 1440 outlier issue, provided complete subsequent remediation steps and operation safety disclosure.",
  "source_extraction_id": "4499262fca1948ba81db5e51e3631ebe",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/new_tenant_daylog_acceptance.md",
      "to_uri": "viking://user/alice/memories/trajectories/new_tenant_daylog_validation_script_generation_20261105014431_e93a55694607b6ea.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-05T02:45:03.276502+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/new_tenant_daylog_acceptance.md",
      "to_uri": "viking://user/alice/memories/trajectories/c10_over_1440_abnormal_value_cleanup_script_generation_20261105014431_e93a55694607b6ea.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-05T02:45:03.276536+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/new_tenant_daylog_acceptance.md",
      "to_uri": "viking://user/alice/memories/experiences/validate_pre_patch_assessment_sql.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-05T02:45:03.276548+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/new_tenant_daylog_acceptance.md",
      "to_uri": "viking://user/alice/memories/experiences/new_tenant_daylog_validation_script_generation.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-05T02:45:03.276553+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/new_tenant_daylog_acceptance.md",
      "to_uri": "viking://user/alice/memories/experiences/课程学习时长数据全链路处理规范.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-05T02:45:03.276565+00:00"
    }
  ],
  "memory_type": "cases"
}
-->