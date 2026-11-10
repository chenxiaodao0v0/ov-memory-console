# 团队ACL隔离方案POC验证

## Task Signature
完成Openviking团队空间ACL隔离方案全量POC实测，验证隔离效果、真实成本和隐藏约束，输出可直接落地的实现方案

## Input
{"summary":"用户要求团队资源与外部完全隔离，实测补建group+设ACL+开开关的真实成本和效果，输出可落地方案","preconditions":["已部署可正常运行的Openviking实例","持有admin key和多个测试用户账号"]}

## Rubric
{"name":"团队ACL隔离POC验证评估标准","description":"验证POC输出的方案是否真实可用、成本可控、隔离效果达标","criteria":[{"name":"隔离效果验证通过","description":"非成员读/写/列目录/语义召回全部返回403或0条命中，完全隔离","required":true,"weight":0.3},{"name":"成本实测准确","description":"建团队全流程API调用次数、耗时、是否需要reindex等数据全部为实测结果，无推理假设","required":true,"weight":0.3},{"name":"约束和坑点全部识别","description":"所有隐藏约束、权限边界、潜在风险全部被实测发现并记录","required":true,"weight":0.2},{"name":"输出可落地方案","description":"给出明确的可直接实现的权限模型选择和落地步骤","required":true,"weight":0.2}]}

## Evidence
本次会话完成了全量POC实测，所有测试结果均有真实返回码作为证据，验证了隔离效果、操作成本、全部隐藏约束，最终选定模型B作为落地方案，无纯推理内容。

## Linked Experiences
- [openviking团队资源隔离方案落地](../experiences/openviking团队资源隔离方案落地.md)
- [openviking命名空间与索引行为约束](../experiences/openviking命名空间与索引行为约束.md)
- [openviking共享技能权限约束](../experiences/openviking共享技能权限约束.md)
- [openviking acl配置方式核验](../experiences/openviking acl配置方式核验.md)

# 团队ACL隔离方案POC验证

## Task Signature
完成Openviking团队空间ACL隔离方案全量POC实测，验证隔离效果、真实成本和隐藏约束，输出可直接落地的实现方案

## Input
{"summary":"用户要求团队资源与外部完全隔离，实测补建group+设ACL+开开关的真实成本和效果，输出可落地方案","preconditions":["已部署可正常运行的Openviking实例","持有admin key和多个测试用户账号"]}

## Rubric
{"name":"团队ACL隔离POC验证评估标准","description":"验证POC输出的方案是否真实可用、成本可控、隔离效果达标","criteria":[{"name":"隔离效果验证通过","description":"非成员读/写/列目录/语义召回全部返回403或0条命中，完全隔离","required":true,"weight":0.3},{"name":"成本实测准确","description":"建团队全流程API调用次数、耗时、是否需要reindex等数据全部为实测结果，无推理假设","required":true,"weight":0.3},{"name":"约束和坑点全部识别","description":"所有隐藏约束、权限边界、潜在风险全部被实测发现并记录","required":true,"weight":0.2},{"name":"输出可落地方案","description":"给出明确的可直接实现的权限模型选择和落地步骤","required":true,"weight":0.2}]}

## Evidence
本次会话完成了全量POC实测，所有测试结果均有真实返回码作为证据，验证了隔离效果、操作成本、全部隐藏约束，最终选定模型B作为落地方案，无纯推理内容。

## Linked Experiences
- [openviking团队资源隔离方案落地](../experiences/openviking团队资源隔离方案落地.md)
- [openviking命名空间与索引行为约束](../experiences/openviking命名空间与索引行为约束.md)
- [openviking共享技能权限约束](../experiences/openviking共享技能权限约束.md)
- [openviking acl配置方式核验](openviking acl配置规范.md)



<!-- MEMORY_FIELDS
{
  "case_name": "团队ACL隔离方案POC验证",
  "task_signature": "完成Openviking团队空间ACL隔离方案全量POC实测，验证隔离效果、真实成本和隐藏约束，输出可直接落地的实现方案",
  "input": "{\"summary\":\"用户要求团队资源与外部完全隔离，实测补建group+设ACL+开开关的真实成本和效果，输出可落地方案\",\"preconditions\":[\"已部署可正常运行的Openviking实例\",\"持有admin key和多个测试用户账号\"]}",
  "rubric": "{\"name\":\"团队ACL隔离POC验证评估标准\",\"description\":\"验证POC输出的方案是否真实可用、成本可控、隔离效果达标\",\"criteria\":[{\"name\":\"隔离效果验证通过\",\"description\":\"非成员读/写/列目录/语义召回全部返回403或0条命中，完全隔离\",\"required\":true,\"weight\":0.3},{\"name\":\"成本实测准确\",\"description\":\"建团队全流程API调用次数、耗时、是否需要reindex等数据全部为实测结果，无推理假设\",\"required\":true,\"weight\":0.3},{\"name\":\"约束和坑点全部识别\",\"description\":\"所有隐藏约束、权限边界、潜在风险全部被实测发现并记录\",\"required\":true,\"weight\":0.2},{\"name\":\"输出可落地方案\",\"description\":\"给出明确的可直接实现的权限模型选择和落地步骤\",\"required\":true,\"weight\":0.2}]}",
  "evidence": "本次会话完成了全量POC实测，所有测试结果均有真实返回码作为证据，验证了隔离效果、操作成本、全部隐藏约束，最终选定模型B作为落地方案，无纯推理内容。",
  "source_extraction_id": "427847e37c3f4fdfa46062ebf007f8dc",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/团队acl隔离方案poc验证.md",
      "to_uri": "viking://user/alice/memories/trajectories/团队资源隔离方案poc验证_20261106033326_6baf8ac615d72633.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-06T05:25:45.863352+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/团队acl隔离方案poc验证.md",
      "to_uri": "viking://user/alice/memories/experiences/openviking团队资源隔离方案落地.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-06T05:25:45.863429+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/团队acl隔离方案poc验证.md",
      "to_uri": "viking://user/alice/memories/experiences/openviking命名空间与索引行为约束.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-06T05:25:45.863449+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/团队acl隔离方案poc验证.md",
      "to_uri": "viking://user/alice/memories/experiences/openviking共享技能权限约束.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-06T05:25:45.863457+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/团队acl隔离方案poc验证.md",
      "to_uri": "viking://user/alice/memories/experiences/openviking acl配置规范.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-06T05:25:45.863461+00:00"
    }
  ],
  "memory_type": "cases"
}
-->