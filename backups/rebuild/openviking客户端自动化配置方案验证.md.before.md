# Openviking客户端自动化配置方案验证

## Task Signature
生成可直接复制使用的单提示词，让同事在任意支持的AI客户端执行一次即可自动完成Openviking passthrough模式接入配置

## Input
{"summary":"用户要求生成一份同事接入Openviking网关的操作指南，仅需粘贴一次提示词即可自动完成各客户端配置，无需手动修改配置文件","preconditions":["Openviking网关已启用passthrough模式","用户已获取个人网关密钥和自有服务商密钥"]}

## Rubric
{"name":"自动化配置方案验证标准","description":"提示词可在支持的三类客户端上正确执行，配置安全无副作用，生成的指南可直接发给同事使用","criteria":[{"name":"客户端识别正确","description":"Agent可自动识别当前运行的客户端类型（Claude Code/Codex CLI/DSH），输出判断依据，不支持的客户端直接提示不支持自动化配置","required":true,"weight":0.25},{"name":"配置操作安全","description":"修改配置前自动备份原文件为带时间戳的bak文件，密钥打印时仅显示前8位，文件冲突时先报告不强行覆盖","required":true,"weight":0.3},{"name":"验证逻辑合理","description":"提供不发送真实请求消耗额度的配置检查命令，明确告知用户重启/生效规则和首次验证方法","required":true,"weight":0.25},{"name":"配置正确性","description":"生成的配置完全符合passthrough模式的路径、请求头、环境变量要求，无配置错误","required":true,"weight":0.2}]}

## Evidence
本次会话完成了单提示词自动化配置方案的全流程设计，包含环境识别、备份、配置写入、自检、验证全步骤，明确了密钥打码、不消耗额度验证、冲突不覆盖等安全约束，生成了完整的可直接交付的客户端接入指南。

## Linked Experiences
- [openviking客户端自动配置指南生成](../experiences/openviking客户端自动配置指南生成.md)
- [passthrough网关502连通性排查](../experiences/passthrough网关502连通性排查.md)

# Openviking客户端自动化配置方案验证

## Task Signature
生成可直接复制使用的单提示词，让同事在任意支持的AI客户端执行一次即可自动完成Openviking passthrough模式接入配置

## Input
{"summary":"用户要求生成一份同事接入Openviking网关的操作指南，仅需粘贴一次提示词即可自动完成各客户端配置，无需手动修改配置文件","preconditions":["Openviking网关已启用passthrough模式","用户已获取个人网关密钥和自有服务商密钥"]}

## Rubric
{"name":"自动化配置方案验证标准","description":"提示词可在支持的三类客户端上正确执行，配置安全无副作用，生成的指南可直接发给同事使用","criteria":[{"name":"客户端识别正确","description":"Agent可自动识别当前运行的客户端类型（Claude Code/Codex CLI/DSH），输出判断依据，不支持的客户端直接提示不支持自动化配置","required":true,"weight":0.25},{"name":"配置操作安全","description":"修改配置前自动备份原文件为带时间戳的bak文件，密钥打印时仅显示前8位，文件冲突时先报告不强行覆盖","required":true,"weight":0.3},{"name":"验证逻辑合理","description":"提供不发送真实请求消耗额度的配置检查命令，明确告知用户重启/生效规则和首次验证方法","required":true,"weight":0.25},{"name":"配置正确性","description":"生成的配置完全符合passthrough模式的路径、请求头、环境变量要求，无配置错误","required":true,"weight":0.2}]}

## Evidence
本次会话完成了单提示词自动化配置方案的全流程设计，包含环境识别、备份、配置写入、自检、验证全步骤，明确了密钥打码、不消耗额度验证、冲突不覆盖等安全约束，生成了完整的可直接交付的客户端接入指南。

## Linked Experiences
- [openviking客户端自动配置指南生成](openviking多客户端自动配置指南生成.md)
- [passthrough网关502连通性排查](../experiences/passthrough网关502连通性排查.md)



<!-- MEMORY_FIELDS
{
  "case_name": "Openviking客户端自动化配置方案验证",
  "task_signature": "生成可直接复制使用的单提示词，让同事在任意支持的AI客户端执行一次即可自动完成Openviking passthrough模式接入配置",
  "input": "{\"summary\":\"用户要求生成一份同事接入Openviking网关的操作指南，仅需粘贴一次提示词即可自动完成各客户端配置，无需手动修改配置文件\",\"preconditions\":[\"Openviking网关已启用passthrough模式\",\"用户已获取个人网关密钥和自有服务商密钥\"]}",
  "rubric": "{\"name\":\"自动化配置方案验证标准\",\"description\":\"提示词可在支持的三类客户端上正确执行，配置安全无副作用，生成的指南可直接发给同事使用\",\"criteria\":[{\"name\":\"客户端识别正确\",\"description\":\"Agent可自动识别当前运行的客户端类型（Claude Code/Codex CLI/DSH），输出判断依据，不支持的客户端直接提示不支持自动化配置\",\"required\":true,\"weight\":0.25},{\"name\":\"配置操作安全\",\"description\":\"修改配置前自动备份原文件为带时间戳的bak文件，密钥打印时仅显示前8位，文件冲突时先报告不强行覆盖\",\"required\":true,\"weight\":0.3},{\"name\":\"验证逻辑合理\",\"description\":\"提供不发送真实请求消耗额度的配置检查命令，明确告知用户重启/生效规则和首次验证方法\",\"required\":true,\"weight\":0.25},{\"name\":\"配置正确性\",\"description\":\"生成的配置完全符合passthrough模式的路径、请求头、环境变量要求，无配置错误\",\"required\":true,\"weight\":0.2}]}",
  "evidence": "本次会话完成了单提示词自动化配置方案的全流程设计，包含环境识别、备份、配置写入、自检、验证全步骤，明确了密钥打码、不消耗额度验证、冲突不覆盖等安全约束，生成了完整的可直接交付的客户端接入指南。",
  "source_extraction_id": "c305d21bc4544ee080e9d38912db47f4",
  "version": 1,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/cases/openviking客户端自动化配置方案验证.md",
      "to_uri": "viking://user/alice/memories/trajectories/openviking客户端配置部署_20261104082906_4950a6824f294626.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:52:40.132410+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/openviking客户端自动化配置方案验证.md",
      "to_uri": "viking://user/alice/memories/experiences/openviking客户端自动配置指南生成.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:52:40.132452+00:00"
    },
    {
      "from_uri": "viking://user/alice/memories/cases/openviking客户端自动化配置方案验证.md",
      "to_uri": "viking://user/alice/memories/experiences/passthrough网关502连通性排查.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-04T08:52:40.132468+00:00"
    }
  ],
  "memory_type": "cases"
}
-->