# 团队记忆回流 · 功能检查清单

> ⚠️ **历史记录（2026-12-07 标注）**：清单里涉及「`team-memory` 目录 / 团队共享目录」的条目已不适用（目录已删除）。现行口径以 `src/domain/memcopy.py` / `teamsync.py` 为准。

> **这份文件是这项功能的唯一事实源。** 你每列一个功能点，我在这里补一条判定、证据和待办；
> 讨论中推翻过的结论直接改这里，不留在聊天记录里。
> 最近更新：2026-11-16 · 对应版本 `0.23.0`

图例：✅ 已实现并验证 · ⚠️ 已实现但有缺口 · ❌ 未实现 · ⏸ 待定

## 一、功能点清单

| # | 功能点（你的原话） | 判定 | 一句话结论 |
| --- | --- | --- | --- |
| **F1** | 同事安装插件，绑定个人 gateway key 可以自动连接上记忆共享控制台，加入团队后自动开启团队记忆回流 | ⚠️ | 主链路已跑通，有 4 处缺口（见 §3） |
| **F2** | 加入团队后，小药丸会通过 gateway key 自动识别团队的名字 | ✅ | 名字取自控制台认下的团队名（0.2.1 起），不再依赖成员机器上的网关管理凭证 |
| **F3** | 在小药丸中切换 gateway key 之后是否记忆的归属会正确改变 | ✅ | 切换=换 `OPENVIKING_GATEWAY_KEY`，下一次请求即按新 key 归属记忆；本机当前就在团队空间 |
| **F4** | 控制台能看到每个团队下一次记忆回流的时间 | ✅ | 团队卡片显示「下次回流 HH:MM（约 N 分钟后）」，详情页补周期；`/api/team/sync` 的 `next_run_at` 实测随调度推进（16:08 轮 → 下次 16:38） |
| **F5** | 团队记忆在增量里 commit 之后的产物，直接复制到成员个人记忆 | ✅ | 0.23.0：读归档 `memory_diff.json` 的 `adds/updates.after`，写进成员 `memories/团队/<团队标识>/`；实测 12 会话 23 份 1.4 s、重跑全 skip；`profile` 与过程类排除 |

## 二、F1 拆解

| 子项 | 判定 | 实现位置 / 证据 |
| --- | --- | --- |
| 1.1 同事装插件 | ✅ | `scripts/install.mjs --profile <dir>`，写入 profile 的托管块并重启 DSH 生效 |
| 1.2 绑定个人 key | ✅ | 主路径是**首装自动认领**：`autoBindFromProvider()`（index.js:323）把 provider 里已有的 `OPENVIKING_GATEWAY_KEY` 认作个人 key；小药丸「绑定 / 换绑」是兜底（index.js 面板 `onBindPersonal`）。个人 key 定"回流落点" |
| 1.3 **绑定即自动连上控制台** | ⚠️ | 连接不来自 key。地址与 token 在**安装时**写进同事机器的 `cordis.patch.yml`（`syncBaseURL` / `syncToken`），插件不做服务发现 |
| 1.4 加入团队自动登记 | ✅ | 加团队 key 触发 `add()` → `registerJoin()`（index.js:479）→ `POST /api/team/join` → 控制台 `register_join`（teams.py:347）解析 key 身份、绑定团队、加成员 |
| 1.5 登记后自动开启回流 | ✅ | 调度器每 `team_sync_interval_seconds`(1800s) 跑一轮；`members_of()`（teamsync.py:300）直接读成员表，新人下一轮自动纳入，无需管理员操作 |
| 1.6 退团 / 换绑个人 key 后停止回流 | ❌ | 插件 `remove()` 只删本地 key、`bindPersonal()` 不发请求，控制台成员表不变 → 记忆继续回流向旧身份 |

### 1.5 的本机实测证据

- `rd-team` 成员表：`TeamRD(owner)` + `alice(member, added_at=2026-11-13T18:13:41+08:00)`
- `team_sync`：alice 名下 6 条 `done`，水位最新推进到 `2026-11-16T02:19:00Z`
- 结论：这条链（贴 key → 登记 → 定时回流）是真的在跑，不是纸面功能

## 三、F2 拆解：团队名的来源

| 子项 | 判定 | 说明 |
| --- | --- | --- |
| 2.1 名字由 key 决定，不需要手填 | ✅ | 加入团队只粘 key，名字自动出；控制台 `register_join` 反查 key 得到团队，返回 `teams[].name` |
| 2.2 成员机器上也能拿到真名 | ✅（0.2.1 / 0.2.2 修） | 旧实现走网关 `/admin/keys` 反查，成员机器没有 admin 凭证 → 只能落 `未命名 ovgw_…`。现在两条兜底：① 名字反查走控制台 `/api/identity/resolve`（免 token，0.2.2）；② join 成功用控制台返回的团队名改写标签（`applyJoinNames()`，0.2.1） |
| 2.3 名字变更后同步 | ⚠️ | 只在 join 成功那一刻改写；控制台里改团队名后，成员本地标签不会自动更新（需重新加入或换绑一次） |

**实测（2026-11-16，本机真实 key、无 token）**

```
POST /api/team/join  →  200
{"personal_user":"alice","personal_label":"陈嘉帅 · 本地默认客户端",
 "teams":[{"team_id":"rd-team","name":"研发团队","key_id":"111fab70c33f55eb","added":false}],"missing":[]}
```

`key_id` = team key 的 sha256 前 16 位（`111fab70c33f55eb`），插件据此把本地那把 team key 的标签改成 `研发团队`。
插件侧单测：`node --test` 52 项通过（新增「成员机器上没有 admin 凭证也能拿到团队名」一例）。

## 四、F3 拆解：切换 key 与记忆归属

| 子项 | 判定 | 说明 / 证据 |
| --- | --- | --- |
| 3.1 切换动作只换凭据 | ✅ | `activate()` 只做 `credentials.set(credentialRef, item.key)`（[index.js:456](../../ov-memory-console/README.md) 见 `activate`），provider 的 `apiKeyEnv` 每请求读取，所以不用重启 |
| 3.2 key 决定主人 | ✅ | 网关 `/gateway/admin/keys` 按 sha256 映射：个人 key → `alice`，团队 key → `TeamRD` |
| 3.3 归属真的跟着变 | ✅ | 当前 DSH 生效的 key 是团队那把（`ovgw_-dCr…`，tail `qs0iPk`），本轮会话注入的记忆块全部是 `viking://user/TeamRD/…` → 已切到团队空间，且没有重启 DSH |
| 3.4 药丸跟着变 | ✅ | 切换成功后广播 `dsh-gateway-switch:state`，记忆药丸重渲染：`记忆 随<当前 key 名>` + 绿点（[client.js `memoryLabel`](../../ov-memory-console/README.md)） |
| 3.5 装了记忆插件时 | ⚠️ | 若 `@openviking/dsh-memory-plugin` 在 `dsh.profile.bundles` 里，归属由 `ovcli.conf` 的 `api_key` 钉死，切 key **不改**记忆空间（药丸转琥珀色 `记忆 alice`）。本机未装该插件，所以是绿灯 `随key` |
| 3.6 会话中途切换 | ⚠️ | 已发出的消息已写进旧空间，新消息写新空间：同一会话可能横跨两个空间，插件目前只有药丸提示，没有显式分叉提醒 |

**一条对试点有影响的注意事项**：切到团队 key 之后，这一轮对话的内容会写进**团队空间**（`TeamRD`），团队成员都能看到。给同事测试时要说清"切到团队 key 后说话即共享"。

## 五、待办清单

| # | 待办 | 为什么必须做 | 最小方案 | 成本 | 状态 |
| --- | --- | --- | --- | --- | --- |
| **D1** | 换绑个人 key / 删除团队 key 时同步控制台 | 不修就会把团队记忆继续搬到旧身份或已退团人的空间，是**数据流向错误** | 换绑后调一次 `registerJoin()`；删团队 key 后调 `POST /api/team/members {action:"remove"}` 移除旧个人 user | ~30 行 | 待做 |
| **D2** | 登记失败自动重试（或改掉骗人的文案） | 现在 `pendingJoins` 只写不读，`state()` 不重试，而 UI 写的是「下次打开面板会自动重试」 | `state()` 发现 pending 就异步补一次（8s 超时，不阻塞返回） | ~10 行 | 待做 |
| **D3** | 加入后立即触发一轮该团队回流 | 现状最坏要等 ~60 分钟（调度 30 min + 会话空闲 30 min）才看到第一条 | join 成功后 `run_async(team_id)` | ~3 行 | 待做 |
| **D4** | 安装包内置默认控制台地址、token 走环境变量 | 不传参时默认写 `http://localhost:8765` + 空 token（install.mjs:77-79），对同事是错的，且失败静默 | 插件 0.2.0：包内 `cordis.patch.yml` 默认 `http://192.168.10.4:8765`；`syncToken`/`syncBaseURL` 支持 `DSH_SYNC_TOKEN`/`DSH_SYNC_URL` 环境变量兜底 | ~6 行 | ✅ 已完成（2026-11-16，51 项测试通过） |
| **D6** | 插件分发改成 DSH 官方安装通道（GitLab git 依赖） | 现在靠拷 `node_modules` + 手改 patch，换机器就丢；同事也没法自助装 | 插件仓库推到 GitLab，同事 `dsh plugin --profile desktop add git+https://…`；DSH 自动写入 `dsh.profile.bundles` 并启用 | 0 代码（配置即用） | ✅ 已完成（`git@git.exexm.com:jiashuai.chen/dsh-gateway-switch`，远端 clone 验证 51 项测试通过，git spec 安装实测 5 个文件、`dsh.bundle` 保留、默认地址正确） |
| **D7** | 成员安装零配置（join 免 token） | 每台机器要配一次环境变量；而 token 又是全权限口令，发给不该进门的人不划算 | 控制台 `TOKEN_FREE_PATHS = {health, team/join}`（[app.py:34](../../ov-memory-console/app.py)），插件侧 0 改动 | 1 行 | ✅ 已完成（2026-11-16，实测 4 条） |
| **D8** | 成员机器首装无法自动认领个人 key | `autoBindFromProvider()` 要求先反查到 key 名字（需要网关 admin 凭证），成员机器没有 → 首装必须手粘一次个人 key | 名字反查加控制台兜底：`/api/identity/resolve` 免 token，插件 `consoleIdentity()` 在网关查不到时改问控制台（0.2.2） | ~25 行 | ✅ 已完成（2026-11-16，53 项测试通过，live 实测无 token 反查出 `陈嘉帅 · 本地默认客户端` / `alice`） |
| **D5** | 公司阶段改用一次性邀请码 | 现在这个长期 token 谁拿到都能把自己加进任意团队并开始收团队记忆 | 控制台签发 invite（限团队/限次数/24h） | 未排期 | 待定 |

### 已知前提（不是缺陷，但必须告诉同事）

1. 个人 key 必须属于**同一个 OpenViking 账号**，否则 join 返回 400「这把个人 key 不在当前账号里」。
2. 服务端必须保留用户明文 `api_key`：回流重放取的是 `client.user_key(personal_user)`（ovclient.py:248），不是同事贴的 gateway key。开启 key 哈希后这条路会断。

## 六、环境事实（验收时对照）

| 项 | 值 |
| --- | --- |
| 控制台 | `http://192.168.10.4:8765`，监听 `0.0.0.0:8765`，版本 `0.20.0` |
| 控制台 token | `<控制台 token，见本机 config.json>`（config.json `console_token`） |
| 防火墙 | 规则 `ov-memory-console-8765` 入站允许，Domain/Private，已启用 |
| 团队 | `rd-team`（研发团队），`memory_user=TeamRD`，`gateway_key_id=111fab70c33f55eb` |
| 回流参数 | 间隔 1800s、首轮延迟 60s、最小空闲 1800s、总并发 12、单成员并发 2、最多 30 会话 |
| 落点 | 每个成员自己的空间 `viking://user/<member>/sessions/team-sync-…`，再走 OV commit 生成记忆 |

## 七、更新记录

| 日期 | 变更 |
| --- | --- |
| 2026-11-16 | 建立清单；录入 F1 判定（⚠️）；登记 D1–D5 待办；确认 rd-team/alice 回流证据 |
| 2026-11-16 | D4 完成（插件 0.2.0：内置团队地址 + 环境变量注入）；新增 D6（GitLab 分发），插件仓库已 `git init` 并提交 |
| 2026-11-16 | F2 判定：名字来源改为控制台 join 结果（0.2.1）；实测 join 返回 `研发团队` + `key_id`；登记 D8（成员首装需手粘一次个人 key） |
| 2026-11-16 | F4 完成（控制台 0.20.1）：团队卡片 + 详情显示下次回流时间；实测一轮 `current 8 / done 1`、耗时 48.9 s，下一轮时间自动推进到 16:38:55 |
| 2026-11-16 | F3 判定：切换 key 后归属正确改变（本机当前生效团队 key，会话记忆落在 TeamRD 空间）；登记 3.5（记忆插件在场时钉死归属）、3.6（会话中途切换跨空间）两个边界 |
| 2026-11-16 | D8 完成（0.2.2）：`/api/identity/resolve` 免 token，插件名字反查加控制台兜底 → 成员机器首装也能自动认领 + 真名；53 项测试通过 |
| 2026-11-16 | D7 完成：`/api/team/join` 纳入免 token 集合；实测无 token join 返回业务 400（已进业务逻辑）、无 token 读 shares/删团队仍 401、带 token 正常 200；插件零配置（不设环境变量、包内无 token） |
| 2026-11-16 | D6 完成：推送到 `git.exexm.com/jiashuai.chen/dsh-gateway-switch`（SSH），远端 clone 跑测试 51/51 通过；`npm i git+ssh://…` 实测包装完整、`dsh.bundle.patch` 保留、默认地址 `192.168.10.4:8765` |
