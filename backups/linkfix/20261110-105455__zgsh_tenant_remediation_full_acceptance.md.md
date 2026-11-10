# zgsh_tenant_remediation_full_acceptance

## Task Signature
Complete end-to-end zgsh tenant learning duration remediation, pass all acceptance criteria, and deliver 3 mandatory pre-onboarding checkpoints SOP to prevent same issue for future new tenants

## Input
{"summary":"Complete full zgsh tenant learning duration remediation, verify all acceptance metrics meet requirements, deliver reusable 3-checkpoint new tenant onboarding guard workflow to avoid similar issues for future new tenants","preconditions":["All 4 remediation SQL nodes (42,43,44,45) executed successfully, DolphinScheduler SaasSql task environment available, zgsh tenant data tables accessible"]}

## Rubric
{"name":"Full zgsh remediation and new tenant guard workflow evaluation","description":"Verify full remediation passes all acceptance, no remaining dirty values, and delivered reusable 3-checkpoint SOP prevents recurrence for new tenants","criteria":[{"name":"All acceptance metrics passed","description":"pct_filled >=89%, passed_zero <=400000, over_14400=0, max_minutes <=14400, sum_minutes between 1.6 and 1.8 hundred million minutes","required":true,"weight":0.4},{"name":"Remaining zero duration rows root cause fully analyzed","description":"All 370k+ zero duration rows are classified by pass_by mask, business explanation for each category is clear, no unaccounted {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} data","required":true,"weight":0.3},{"name":"3 mandatory new tenant pre-onboarding checkpoints delivered","description":"Source health check before initialization, dual source merge for migrated tenants, final acceptance gate are all documented with executable SQL and SOP checklist","required":true,"weight":0.3}]}

## Evidence
This session completed full end-to-end zgsh tenant learning duration remediation, all acceptance criteria passed (pct_filled=89.11%, over_14400=0, max_minutes=14261.51, sum_minutes=167839752.33), all 370k+ remaining zero duration rows are classified by pass_by mask with clear business explanation, delivered 3 mandatory pre-onboarding checkpoints SOP and executable self-check SQL to prevent same issue for all future new tenants.

## Linked Experiences
- [course_learning_duration_outlier_cleanup](../experiences/course_learning_duration_outlier_cleanup.md)
- [diagnose_course_watch_duration_data_quality_issues](../experiences/diagnose_course_watch_duration_data_quality_issues.md)
- [large_scale_learning_duration_backfill](../experiences/large_scale_learning_duration_backfill.md)
- [detail_table_empty_user_fields_backfill](../experiences/detail_table_empty_user_fields_backfill.md)
- [course_summary_recompute_after_detail_update](../experiences/course_summary_recompute_after_detail_update.md)
- [new_tenant_course_summary_onboarding_checklist](../experiences/new_tenant_course_summary_onboarding_checklist.md)
- [new_tenant_onboarding_self_check_process](../experiences/new_tenant_onboarding_self_check_process.md)

# zgsh_tenant_remediation_full_acceptance

## Task Signature
Complete end-to-end zgsh tenant learning duration remediation, pass all acceptance criteria, and deliver 3 mandatory pre-onboarding checkpoints SOP to prevent same issue for future new tenants

## Input
{"summary":"Complete full zgsh tenant learning duration remediation, verify all acceptance metrics meet requirements, deliver reusable 3-checkpoint new tenant onboarding guard workflow to avoid similar issues for future new tenants","preconditions":["All 4 remediation SQL nodes (42,43,44,45) executed successfully, DolphinScheduler SaasSql task environment available, zgsh tenant data tables accessible"]}

## Rubric
{"name":"Full zgsh remediation and new tenant guard workflow evaluation","description":"Verify full remediation passes all acceptance, no remaining dirty values, and delivered reusable 3-checkpoint SOP prevents recurrence for new tenants","criteria":[{"name":"All acceptance metrics passed","description":"pct_filled >=89%, passed_zero <=400000, over_14400=0, max_minutes <=14400, sum_minutes between 1.6 and 1.8 hundred million minutes","required":true,"weight":0.4},{"name":"Remaining zero duration rows root cause fully analyzed","description":"All 370k+ zero duration rows are classified by pass_by mask, business explanation for each category is clear, no unaccounted {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} data","required":true,"weight":0.3},{"name":"3 mandatory new tenant pre-onboarding checkpoints delivered","description":"Source health check before initialization, dual source merge for migrated tenants, final acceptance gate are all documented with executable SQL and SOP checklist","required":true,"weight":0.3}]}

## Evidence
This session completed full end-to-end zgsh tenant learning duration remediation, all acceptance criteria passed (pct_filled=89.11%, over_14400=0, max_minutes=14261.51, sum_minutes=167839752.33), all 370k+ remaining zero duration rows are classified by pass_by mask with clear business explanation, delivered 3 mandatory pre-onboarding checkpoints SOP and executable self-check SQL to prevent same issue for all future new tenants.

## Linked Experiences
- [course_learning_duration_outlier_cleanup](zgsh_learning_duration_outlier_cleanup.md)
- [diagnose_course_watch_duration_data_quality_issues](../experiences/diagnose_course_watch_duration_data_quality_issues.md)
- [large_scale_learning_duration_backfill](../experiences/large_scale_learning_duration_backfill.md)
- [detail_table_empty_user_fields_backfill](../experiences/detail_table_empty_user_fields_backfill.md)
- [course_summary_recompute_after_detail_update](../experiences/course_summary_recompute_after_detail_update.md)
- [new_tenant_course_summary_onboarding_checklist](../experiences/new_tenant_course_summary_onboarding_checklist.md)
- [new_tenant_onboarding_self_check_process](../experiences/new_tenant_onboarding_self_check_process.md)



<!-- MEMORY_FIELDS
{
  "case_name": "zgsh_tenant_remediation_full_acceptance",
  "task_signature": "Complete end-to-end zgsh tenant learning duration remediation, pass all acceptance criteria, and deliver 3 mandatory pre-onboarding checkpoints SOP to prevent same issue for future new tenants",
  "input": "{\"summary\":\"Complete full zgsh tenant learning duration remediation, verify all acceptance metrics meet requirements, deliver reusable 3-checkpoint new tenant onboarding guard workflow to avoid similar issues for future new tenants\",\"preconditions\":[\"All 4 remediation SQL nodes (42,43,44,45) executed successfully, DolphinScheduler SaasSql task environment available, zgsh tenant data tables accessible\"]}",
  "rubric": "{\"name\":\"Full zgsh remediation and new tenant guard workflow evaluation\",\"description\":\"Verify full remediation passes all acceptance, no remaining dirty values, and delivered reusable 3-checkpoint SOP prevents recurrence for new tenants\",\"criteria\":[{\"name\":\"All acceptance metrics passed\",\"description\":\"pct_filled >=89%, passed_zero <=400000, over_14400=0, max_minutes <=14400, sum_minutes between 1.6 and 1.8 hundred million minutes\",\"required\":true,\"weight\":0.4},{\"name\":\"Remaining zero duration rows root cause fully analyzed\",\"description\":\"All 370k+ zero duration rows are classified by pass_by mask, business explanation for each category is clear, no unaccounted {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} data\",\"required\":true,\"weight\":0.3},{\"name\":\"3 mandatory new tenant pre-onboarding checkpoints delivered\",\"description\":\"Source health check before initialization, dual source merge for migrated tenants, final acceptance gate are all documented with executable SQL and SOP checklist\",\"required\":true,\"weight\":0.3}]}",
  "evidence": "This session completed full end-to-end zgsh tenant learning duration remediation, all acceptance criteria passed (pct_filled=89.11%, over_14400=0, max_minutes=14261.51, sum_minutes=167839752.33), all 370k+ remaining zero duration rows are classified by pass_by mask with clear business explanation, delivered 3 mandatory pre-onboarding checkpoints SOP and executable self-check SQL to prevent same issue for all future new tenants.",
  "source_extraction_id": "50c071f339154bd1a7eb06b3dc6b07c3",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_tenant_remediation_full_acceptance.md",
      "to_uri": "viking://user/alice/memories/trajectories/fix_course_summary_duration_anomaly_20261104055209_607019531bbe31a1.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:08:22.180576+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_tenant_remediation_full_acceptance.md",
      "to_uri": "viking://user/alice/memories/trajectories/new_tenant_onboarding_self_check_20261104055209_607019531bbe31a1.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:08:22.180608+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_tenant_remediation_full_acceptance.md",
      "to_uri": "viking://user/alice/memories/experiences/detail_table_empty_user_fields_backfill.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:08:22.180636+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_tenant_remediation_full_acceptance.md",
      "to_uri": "viking://user/alice/memories/experiences/course_summary_recompute_after_detail_update.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:08:22.180640+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_tenant_remediation_full_acceptance.md",
      "to_uri": "viking://user/alice/memories/experiences/new_tenant_onboarding_self_check_process.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:08:22.180649+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/zgsh_tenant_remediation_full_acceptance.md",
      "to_uri": "viking://user/alice/memories/experiences/课程学习时长数据全链路处理规范.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:08:22.180621+00:00"
    }
  ],
  "memory_type": "cases"
}
-->