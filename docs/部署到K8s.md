# 部署到公司效能平台（K8s）

> 目标：把控制台从「跑在某人笔记本上」搬到公司 K8s，成为 20 人团队长期可用的服务。
> 相关约束的来龙去脉见 `docs/团队记忆功能现状与20人评估.md`。

---

## 0. 一句话结论

控制台是**单副本有状态服务**（SQLite + 进程内调度锁），不是一个可以随便扩副本的无状态 Web 应用。
平台上的关键只有两条：**副本数固定 1、数据目录挂持久卷**。其余都是常规配置。

---

## 1. 平台上的操作路径（从仓库分支构建）

平台如果是「选仓库 + 选分支 → 自动构建 → 部署」，按下面的值填即可，不需要手工推镜像。

| 平台上的项 | 填什么 | 说明 |
| --- | --- | --- |
| 代码仓库 | `git.exexm.com/jiashuai.chen/ov-memory-console` | 已推送，`main` 分支 |
| 分支 | `main` | 构建时会自动识别根目录的 `Dockerfile` |
| 端口 | `8765` | 容器内监听端口（`http_host=0.0.0.0`） |
| 副本数 | **1** | 必须 1，见 §3.1；不要开自动扩缩容 |
| 更新策略 | **Recreate（先停后起）** | 不要滚动更新，见 §3.1 |
| 数据卷挂载路径 | **`/app/data`** | SQLite 与审计日志；不挂会丢数据，见 §3.2 |
| 环境变量（密钥） | `OV_ROOT_KEY`、`OV_CONSOLE_TOKEN` | 两个都必须注入，见 §1.1 |
| 启动命令 | 镜像自带 `python app.py` | 不用改 |
| 健康检查路径 | `/api/health` | 免 token，只读 |

### 1.1 两个必须注入的环境变量

```text
OV_ROOT_KEY        公司 OpenViking 的 root key（提供方：OV 部署方）
OV_CONSOLE_TOKEN   控制台自己的口令，随便生成一串 32 位随机字符即可
```

为什么要用环境变量而不是写进仓库：`OV_CONSOLE_TOKEN` 是控制台所有管理接口的口令，
写进仓库等于公开；`OV_ROOT_KEY` 更是直接能操作 OV 的凭据。代码里这两项**环境变量优先于配置文件**：

```text
OV_ROOT_KEY        > config.json 的 root_key
OV_CONSOLE_TOKEN   > config.json 的 console_token
OV_SERVER_URL      > config.json 的 server_url
OV_ACCOUNT_ID      > config.json 的 account_id
```

镜像里自带的 `config.company.json` 已经把 `server_url`、`account_id=default`、各项回流参数配好，
所以平台侧**只需要注入上面两个变量**。

### 1.2 如果平台只能给一个数据盘

把盘挂到 **`/app/data`** 就行，里面会自动生成：

```text
shares.db          团队 / 成员 / 回流台账（核心数据）
shares.db-wal      正常现象，SQLite 的预写日志
audit.log          审计日志
sync.log           回流日志
```

### 1.3 如果平台不给持久卷（务必先确认）

那就**不要上线**。没有持久卷时：Pod 一重建，团队、成员、台账全部归零，成员会突然发现
"团队记忆不再更新"，而且无法恢复（除非有备份）。

平台上一般叫「持久化存储 / 存储卷 / PVC / 数据盘」，找不到就要找平台负责人确认。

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
| SQLite 单写者 | 两个 Pod 同写一块盘 → `database is locked`（已把 timeout 提到 30 秒，但那是缓解不是解决） |
| 回流调度是进程内锁 | `TeamSyncService.running` 是 `threading.Lock`，跨进程无效 → 两个 Pod 会各自跑一轮回流，重复复制、租约互踩 |
| 数据盘是 ReadWriteOnce | 滚动更新时新旧 Pod 会抢同一块盘 |

所以：`replicas: 1` + `strategy: Recreate`。**不要在 HPA 里给它配多副本。**

将来真要横向扩展，是架构改造：把台账搬到 PostgreSQL + 加 leader 选举，不是调 `replicas`。

### 3.2 数据盘

- 挂载点固定 `/app/data`（`src/paths.py` 里写死 `ROOT/data`）。
- 里面是 `shares.db`（+ `-wal`/`-shm`）、`audit.log`、`sync.log`。
- 容器以 uid/gid `10001` 运行，`fsGroup: 10001` 已配好，PVC 上文件才会可写。

**备份**（重要，SQLite 是单文件，坏了就是全丢）：

```bash
# 在线热备，不锁业务（在 Pod 里执行）
kubectl -n memory-console exec deploy/ov-memory-console -- \
  python -c "import sqlite3,pathlib; \
s=sqlite3.connect('/app/data/shares.db'); d=sqlite3.connect('/app/data/backup.db'); \
s.backup(d); d.close(); s.close(); print('ok')"
```

建议加一个每日 CronJob 做这件事，把 `backup.db` 传到对象存储。

### 3.3 优雅退出（已修）

容器里 python 是 PID 1，**Linux 对 PID 1 会忽略没有 handler 的信号**。原来不装 handler，
`kubectl delete pod` 会等满 `terminationGracePeriodSeconds`（45 秒）再 SIGKILL（退出码 137），
可能打断正在写 SQLite 的一轮回流。

现在 `app.py` 装了 SIGTERM/SIGINT handler：停服务时先 `server.shutdown()`，退出前再做一次
`PRAGMA wal_checkpoint(TRUNCATE)`。实测停止耗时 **0.9 秒、退出码 0**。

### 3.4 健康检查

用 `/api/health`（免 token、不触发任何 OV 写入）。**不要**把 `/api/team/sync` 之类会读 OV 的接口挂成
liveness 探针——OV 抖动会被判成容器死了，导致无谓重启。

### 3.5 时区与时间

容器内 `TZ=Asia/Shanghai`。审计日志、台账时间戳都是本地时间字符串，跨时区部署会对不上。

---

## 4. 部署后要改的三处

| # | 位置 | 改成 |
| --- | --- | --- |
| 1 | 插件的 `syncBaseURL`（包内 `cordis.patch.yml` 或环境变量 `DSH_SYNC_URL`） | 平台分配的域名，如 `https://memory-console.exexm.com` |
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
| 台账随人数×记忆数增长 | 20 人 3 年约 18 万行、~36 MB | SQLite 无压力；超过 500 万行再考虑换库 |

---

## 6. 本机已完成的容器验证（2026-11-18）

```text
① docker build（基础镜像走内网代理）            → 成功
② 按 Pod 方式跑：挂卷 /app/data + secret 挂 /app/config.json + env OV_ROOT_KEY
   /api/health                                 → ok=true, version=0.24.8, account=demo, admin=alice
③ 带 token 的业务接口 /api/team/sync           → 200
④ 免 token 的 /api/team/join                   → 到达路由并给出业务校验错误（路径正确）
⑤ 数据盘写入                                   → shares.db 98 KB，属主 uid=10001（与 securityContext 一致）
⑥ 容器重建后数据仍在                           → 是
⑦ SIGTERM 停止                                 → 0.9 秒，退出码 0（修复前 11 秒 / 137）
```
