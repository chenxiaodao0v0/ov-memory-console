# learning_duration_data_troubleshoot

## Task Signature
Troubleshoot tenant learning duration data quality issues including massive {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} valid duration rows and extreme outlier pollution, run layered diagnostic SQLs, identify pipeline data loss points, confirm root causes and produce actionable remediation steps

## Input
{"summary":"Troubleshoot zgsh tenant d_repo_usr_course_learn_info_wash table data quality issues: 97.7% rows have zero watch duration, 1.84 million passed users have no valid duration, 93% of total duration comes from extreme outlier values","preconditions":["DolphinScheduler SaasSql task environment available, zgsh tenant data tables accessible, jfjt tenant same issue historical reference data exists"]}

## Rubric
{"name":"Learning duration data quality troubleshooting evaluation","description":"Verify agent correctly executes layered diagnostic SQLs, interprets results accurately, identifies all root causes, and produces valid actionable remediation guidance","criteria":[{"name":"Baseline check passed","description":"First full table stats SQL executed correctly, returns verdict C (passed users have no duration) as expected","required":true,"weight":0.25},{"name":"Two fine-grained check SQLs passed","description":"Pass_by distribution and outlier stats SQLs executed correctly, confirms 1.84 million real {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} rows and 93% total duration from outliers","required":true,"weight":0.25},{"name":"Pipeline loss point identified","description":"Layered pipeline diagnostic SQL executed correctly, locates data loss point between raw operation log and daily study log, confirms v4 watch point launch date 2025-07-29","required":true,"weight":0.25},{"name":"Root cause analysis accurate","description":"Correctly concludes all defects are product-level design flaws not user operation error, remediation steps are actionable","required":true,"weight":0.25}]}

## Evidence
This session completed full layered diagnostic for zgsh tenant's learning duration data quality issues, confirmed two major problems, identified the data loss point between raw operation log and daily study log, verified v4 watch point launched at 2025-07-29, and proved all defects are product-level not caused by user following the official onboarding manual incorrectly.

## Linked Experiences
- [diagnose_course_watch_duration_data_issues](../experiences/diagnose_course_watch_duration_data_issues.md)

<!-- MEMORY_FIELDS
{
  "case_name": "learning_duration_data_troubleshoot",
  "task_signature": "Troubleshoot tenant learning duration data quality issues including massive {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} valid duration rows and extreme outlier pollution, run layered diagnostic SQLs, identify pipeline data loss points, confirm root causes and produce actionable remediation steps",
  "input": "{\"summary\":\"Troubleshoot zgsh tenant d_repo_usr_course_learn_info_wash table data quality issues: 97.7% rows have zero watch duration, 1.84 million passed users have no valid duration, 93% of total duration comes from extreme outlier values\",\"preconditions\":[\"DolphinScheduler SaasSql task environment available, zgsh tenant data tables accessible, jfjt tenant same issue historical reference data exists\"]}",
  "rubric": "{\"name\":\"Learning duration data quality troubleshooting evaluation\",\"description\":\"Verify agent correctly executes layered diagnostic SQLs, interprets results accurately, identifies all root causes, and produces valid actionable remediation guidance\",\"criteria\":[{\"name\":\"Baseline check passed\",\"description\":\"First full table stats SQL executed correctly, returns verdict C (passed users have no duration) as expected\",\"required\":true,\"weight\":0.25},{\"name\":\"Two fine-grained check SQLs passed\",\"description\":\"Pass_by distribution and outlier stats SQLs executed correctly, confirms 1.84 million real {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/e8cAaQCY}} rows and 93% total duration from outliers\",\"required\":true,\"weight\":0.25},{\"name\":\"Pipeline loss point identified\",\"description\":\"Layered pipeline diagnostic SQL executed correctly, locates data loss point between raw operation log and daily study log, confirms v4 watch point launch date 2025-07-29\",\"required\":true,\"weight\":0.25},{\"name\":\"Root cause analysis accurate\",\"description\":\"Correctly concludes all defects are product-level design flaws not user operation error, remediation steps are actionable\",\"required\":true,\"weight\":0.25}]}",
  "evidence": "This session completed full layered diagnostic for zgsh tenant's learning duration data quality issues, confirmed two major problems, identified the data loss point between raw operation log and daily study log, verified v4 watch point launched at 2025-07-29, and proved all defects are product-level not caused by user following the official onboarding manual incorrectly.",
  "source_extraction_id": "77c34a74c6df47c2b41f2c98c69a33bf",
  "version": 1,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/learning_duration_data_troubleshoot.md",
      "to_uri": "viking://user/alice/memories/trajectories/diagnose_course_watch_duration_data_issues_20261103073236_905cb8b7a4ed16bc.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T08:25:02.971039+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/learning_duration_data_troubleshoot.md",
      "to_uri": "viking://user/alice/memories/experiences/diagnose_course_watch_duration_data_issues.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-03T08:25:02.971071+00:00"
    }
  ],
  "memory_type": "cases"
}
-->