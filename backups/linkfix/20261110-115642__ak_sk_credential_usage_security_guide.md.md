## Situation
- User asks about AK/SK ({{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/bImzeTYL}} / {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/pbaUUGCd}}) {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/ARmz1iAr}} usage for internal team services, especially for VoiceHub cloud service integration
- Team internal design rules explicitly forbid storing plaintext AK/SK in logs, code, or response bodies
- Goal is to explain correct usage, security constraints, and safe configuration practices
## Approach
- Explain that AK is a public identity {{ov_privacy:alice:viking://~/privacy/session/cx-01a19a46-2ba6-73d1-a6f0-e0b6288f7073#/values/KRjAlB86}} (equivalent to username) and SK is a {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/wU7PHbPs}} HMAC signature key that must never be exposed publicly
- List common usage scenarios: cloud vendor API calls, object storage upload/download, internal platform service authentication
- Follow team internal design rules: only store SK reference IDs in configuration, never store plaintext SK values anywhere except dedicated key management service
- Instruct users to never paste AK/SK into chat dialogs, git repositories, or plaintext config files
- Recommend using environment variable references (e.g. ${SERVICE_SK}) for configuration injection, or store {{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/dC1utaK0}} in system key store / team environment variable management tool
## Reflect
- Never expose or output any real plaintext AK/SK values in any output or log
- Never allow SK to be sent to frontend clients or included in API response bodies
- Do not use this guide for single static API key authentication scenarios that do not use HMAC signed AK/SK pairs

<!-- MEMORY_FIELDS
{
  "experience_name": "ak_sk_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/ARmz1iAr}}_usage_security_guide",
  "status": "draft",
  "version": 2,
  "links": [
    {
      "from_uri": "viking://user/alice/memories/experiences/ak_sk_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/ARmz1iAr}}_usage_security_guide.md",
      "to_uri": "viking://user/alice/memories/trajectories/422_role_error_troubleshooting_20261106074110_ba58f430b8d1293a.md",
      "link_type": "derived_from",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-06T10:17:58.652995+00:00"
    }
  ],
  "backlinks": [
    {
      "from_uri": "viking://user/alice/memories/cases/ov_memory_console_env_config_transform.md",
      "to_uri": "viking://user/alice/memories/experiences/ak_sk_{{ov_privacy:alice:viking://~/privacy/session/cx-01a17c61-5e28-7b02-9758-e04162cd3afb#/values/ARmz1iAr}}_usage_security_guide.md",
      "link_type": "related_to",
      "weight": 1.0,
      "match_text": null,
      "description": "",
      "created_at": "2026-11-06T10:18:00.061206+00:00"
    }
  ],
  "memory_type": "experiences"
}
-->