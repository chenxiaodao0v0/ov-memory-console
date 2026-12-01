# 部署到公司效能平台（K8s）

> 目标：把控制台从「跑在某人笔记本上」搬到公司 K8s，成为 20 人团队长期可用的服务。
> 相关约束的来龙去脉见 `docs/团队记忆功能现状与20人评估.md`。

---

## 0. 一句话结论

控制台**账本层在 PostgreSQL**（13 张表），容器只保留审计日志与快照，是一个基本无状态的服务。
但**副本数仍然固定为 1**——限制来自进程内状态（回流调度的 running 锁、异步任务看板），
不是数据库。平台上的关键有三条：**副本数 1、注入 `OV_DB_URL`、先跑一次建表脚本**。

---

## 1. 平台上的操作路径（从仓库分支构建）

> ⚠️ **分支必须是 `develop`，不是 `main`，也不是旧的 `test`。**
> 2026-12-01 起团队主分支从 `test` 切到 **`develop`**（`test` 已停止更新）。
> `main` 还停在 0.24.17，落后很多 —— 项目记忆 v2（候选池、批量判定、干系人、
> 记忆详情、增量判定）以及它们的全部修复都在 `develop` 上。
> 从 `main` 构建出来的镜像，页面里连「项目记忆」的表格结构都没有。
>
> 判断线上跑的是哪个版本：**打开 `https://<控制台域名>/api/health`**（免 token），
> 看返回的 `version` 字段。低于仓库 `VERSION` 里的版本号，就说明镜像不是从 `develop` 构建的。

平台如果是「选仓库 + 选分支 → 自动构建 → 部署」，按下面的值填即可，不需要手工推镜像。

| 平台上的项 | 填什么 | 说明 |
| --- | --- | --- |
| 代码仓库 | `git.exexm.com/jiashuai.chen/ov-memory-console` | 已推送 |
| 分支 | **`develop`** | 构建时会自动识别根目录的 `Dockerfile` |
| 端口 | `8765` | 容器内监听端口（`http_host=0.0.0.0`） |
| 副本数 | **1** | 必须 1，见 §3.1；不要开自动扩缩容 |
| 更新策略 | **Recreate（先停后起）** | 不要滚动更新，见 §3.1 |
| 数据卷挂载路径 | **`/app/data`** | 审计日志与快照；不挂丢日志不丢业务，见 §1.2 |
| 环境变量（密钥） | `OV_ROOT_KEY`、`OV_CONSOLE_TOKEN`、`OV_DB_URL` | 三个都必须注入，见 §1.1 |
| 启动命令 | 镜像自带 `python app.py` | 不用改 |
| 健康检查路径 | `/api/health` | 免 token，只读 |

### 1.1 三个必须注入的环境变量

```text
OV_ROOT_KEY        公司 OpenViking 的 root key（提供方：OV 部署方）
OV_CONSOLE_TOKEN   控制台自己的口令，随便生成一串 32 位随机字符即可
OV_DB_URL          PostgreSQL 连接串，形如
                   postgresql://user:pass@pg-host:5432/ov_console?sslmode=require
```

**部署前必须先建表**（应用不会自动建）：

```bash
python scripts/init_db.py --dsn "$OV_DB_URL"
```

账号没有 DDL 权限时，让 DBA 执行 `scripts/schema.pg.sql`；应用启动只校验 `schema_version`，
缺表会降级启动并在 `/api/health` 里写「请先执行 python scripts/init_db.py」。

为什么要用环境变量而不是写进仓库：`OV_CONSOLE_TOKEN` 是控制台所有管理接口的口令，
写进仓库等于公开；`OV_ROOT_KEY` 更是直接能操作 OV 的凭据。代码里这两项**环境变量优先于配置文件**：

```text
OV_ROOT_KEY        > config.json 的 root_key
OV_CONSOLE_TOKEN   > config.json 的 console_token
OV_SERVER_URL      > config.json 的 server_url
OV_ACCOUNT_ID      > config.json 的 account_id
OV_DB_URL          > config.json 的 db_url（配置里默认留空，只走环境变量）
```

镜像里自带的 `config.company.json` 已经把 `server_url`、`account_id=default`、各项回流参数配好，
所以平台侧**只需要注入上面三个变量**。

### 1.2 数据盘里有什么（已经不是核心数据）

把盘挂到 **`/app/data`** 就行，里面是：

```text
audit.log          审计日志（团队/共享/回流的操作流水）
sync.log           运行日志
backups/           提炼前的快照与链接修复备份
conflicts/         冲突标注记录
```

**团队、成员、共享登记、回流台账都在 PostgreSQL**，不在这块盘上。

### 1.3 如果平台不给持久卷

可以上线，但要接受「Pod 重建后审计日志与历史快照丢失」——业务数据在 PG，不受影响。
若合规要求留审计，就给一块 1Gi 的小盘。

---

## 2. 手工部署（平台不支持从仓库构建时才有用）

### 2.1 构建并推送镜像

```bash
docker build \
  --build-arg PYTHON_IMAGE=<内网registry>/library/python:3.13-slim \
  -t <内网registry>/memory-console/ov-memory-console:0.24.10 .

docker push <内网registry>/memory-console/ov-memory-console:0.24.10
```

`Dockerfile` 里基础镜像已参数化（默认 `python:3.13-slim`，拉不到 Docker Hub 时用
`--build-arg PYTHON_IMAGE=` 换成内网地址）。镜像里已包含 `app.py`、`src/`、`web/`、`VERSION`、
`config.company.json`（落成 `/app/config.json`），**零第三方依赖**，不需要装包。

### 2.2 用 k8s/ 目录下的清单

```bash
kubectl apply -f k8s/00-namespace.yaml
kubectl apply -f k8s/10-secret.yaml     # 改成 create secret 命令，别提交真实值
kubectl apply -f k8s/20-pvc.yaml
kubectl apply -f k8s/40-deployment.yaml
kubectl apply -f k8s/50-service.yaml
kubectl apply -f k8s/60-ingress.yaml    # 平台自带网关则跳过
```

### 2.3 验收

```bash
kubectl -n memory-console get pods -w          # 等到 1/1 Running
kubectl -n memory-console port-forward svc/ov-memory-console 8765:80 &
curl -s localhost:8765/api/health | jq .
```

期望输出（关键字段）：

```json
{"ok": true, "version": "0.24.10", "account": "default", "admin_user": "Lisen_Zhang",
 "acl_enabled": true, "publish_root": "viking://resources/team-memory"}
```

---

## 3. 部署时必须知道的约束

### 3.1 只能一个副本

| 原因 | 说明 |
| --- | --- |
| 回流调度是进程内锁 | `TeamSyncService.running` 是 `threading.Lock`，跨进程无效 → 两个 Pod 会各自跑一轮回流，重复复制、租约互踩（`claim` 已用 `SKIP LOCKED`，不会领到同一行，但两轮仍会并行） |
| 异步任务看板在内存 | `jobs.py` 是进程内 dict：提交任务落在 A，轮询打到 B 就查不到 |
| 租户定时归集同理 | 调度器单例假设，多副本会各自触发 |

所以：`replicas: 1` + `strategy: Recreate`。**不要在 HPA 里给它配多副本。**

数据库已经不是障碍（`team_sync` 的领取用 CTE + `SKIP LOCKED` 写好，为多副本留了口子）。
真要横向扩展，剩下的是：调度锁换 `pg_try_advisory_lock`、`jobs` 落库、Service 会话粘性。

### 3.2 数据盘与备份

- 挂载点固定 `/app/data`（`src/paths.py` 里写死 `ROOT/data`）。
- 里面只有 `audit.log`、`sync.log`、`backups/`、`conflicts/`。**业务账本不在这里**。
- 容器以 uid/gid `10001` 运行，`fsGroup: 10001` 已配好，PVC 上文件才会可写。
- 1Gi 足够；丢了只丢审计与历史快照。

**备份对象变了**：账本在 PostgreSQL，备份走 PG 平台的标准体系（`pg_dump` / PITR / 从库），
不再需要拷文件。`data/` 目录按需备份即可（合规要求留审计时再备份 `audit.log`）。

### 3.3 优雅退出（已修）

容器里 python 是 PID 1，**Linux 对 PID 1 会忽略没有 handler 的信号**。原来不装 handler，
`kubectl delete pod` 会等满 `terminationGracePeriodSeconds`（45 秒）再 SIGKILL（退出码 137），
可能打断正在跑的一轮回流（被打断的任务靠租约回收，不会卡死）。

现在 `app.py` 装了 SIGTERM/SIGINT handler：停服务时先 `server.shutdown()`；
退出前 `db.close()` 释放连接池（在跑的事务由 psycopg 回滚）。实测停止耗时 **0.9 秒、退出码 0**。

### 3.4 健康检查

用 `/api/health`（免 token、不触发任何 OV 写入）。**不要**把 `/api/team/sync` 之类会读 OV 的接口挂成
liveness 探针——OV 抖动会被判成容器死了，导致无谓重启。

### 3.5 时区与时间

容器内 `TZ=Asia/Shanghai`。审计日志、台账时间戳都是本地时间字符串，跨时区部署会对不上。

---

## 4. 部署后要改的三处

| # | 位置 | 改成 |
| --- | --- | --- |
| 1 | 插件的 `syncBaseURL`（包内 `cordis.patch.yml` 或环境变量 `DSH_SYNC_URL`） | 平台分配的域名：`https://intra-t-ov-memory-console.exexm.com` |
| 2 | 插件的 `gatewayBaseURL` | 公司网关，如 `https://intra-dev-openviking-memory.exexm.com/gateway` |
| 3 | 同事的安装说明 | 从「填 GitHub 地址 + 粘团队 key」变成「填 GitHub 地址 + 粘团队 key」，控制台地址由插件默认值带过去 |

改完发版一次插件（`0.2.3`），同事重新装或重启即可。

---

## 5. 已知限制（20 人规模可接受，但要知道）

| 限制 | 影响 | 处置 |
| --- | --- | --- |
| 一个插件只能连一个控制台 | 同一人不能同时属于「本地团队」和「公司团队」 | 全部团队统一建在 K8s 这套控制台上即可 |
| 单副本 = 单点 | Pod 挂掉期间没有回流（不影响已复制的记忆） | K8s 自愈重启；回流幂等，恢复后下一轮补齐 |
| 回流有 30 分钟窗口 | 新会话要空闲 30 分钟才进入候选 | `team_sync_min_idle_seconds` 可调小 |
| 台账随人数×记忆数增长 | 20 人 3 年约 18 万行、~36 MB | PostgreSQL 无压力；单表过千万行再谈分区 |

---

## 6. 本机已完成的容器验证（2026-11-18）

```text
① docker build（基础镜像走内网代理）            → 成功
② 按 Pod 方式跑：挂卷 /app/data + secret 挂 /app/config.json + env OV_ROOT_KEY
   /api/health                                 → ok=true, version=0.24.8, account=demo, admin=alice
③ 带 token 的业务接口 /api/team/sync           → 200
④ 免 token 的 /api/team/join                   → 到达路由并给出业务校验错误（路径正确）
⑤ 数据盘写入                                   → audit.log 可写，属主 uid=10001（与 securityContext 一致）
⑥ 容器重建后数据仍在                           → 是
⑦ SIGTERM 停止                                 → 0.9 秒，退出码 0（修复前 11 秒 / 137）
```


## 8. 部署后自检（30 秒）

按顺序做，哪一步不对就停在那一步：

| # | 动作 | 期望 |
| --- | --- | --- |
| 1 | 浏览器打开 `https://<控制台域名>/api/health` | `version` 等于仓库 `VERSION` 文件的值（当前 `0.30.3`） |
| 2 | 强制刷新（Ctrl+Shift+R）后进「项目记忆」 | 卡片列表正常；点卡片能展开详情 |
| 3 | 详情里点任意一条记忆 | 该行下方展开：标题 + 英文原标题 + 摘要块 + `## 字段` 卡片；`ChatLog` 折叠 |
| 4 | 记忆表表头 | `标题 / 干系人 / 来源 / 归集时间` 四列，且数据与表头左右对齐 |

**版本对不上（第 1 步）通常是镜像没换**，不是代码问题：

- Deployment 里 `imagePullPolicy: IfNotPresent` + **镜像 tag 没变** → 节点直接用本地缓存旧镜像，
  重建多少次都是旧的。改 tag（如 `0.30.3`）或改成 `Always` 再 `kubectl rollout restart`。
- 平台「选分支构建」时分支填错（`main` / 旧 `test`）→ 构建出来的可能是旧版本。
