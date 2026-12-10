# ov-memory-console 容器镜像
#
# 运行时依赖：psycopg（PostgreSQL 驱动）+ psycopg_pool（连接池）。
# 账本在 PostgreSQL 里；/app/data 只剩审计日志、快照与备份，K8s 里挂小容量卷即可。
# 配置从 /app/config.json 读；数据库连接串走环境变量，不写进镜像。
# 基础镜像可覆盖：公司内网通常是镜像代理或私有 registry
#   docker build --build-arg PYTHON_IMAGE=<registry>/library/python:3.10-slim -t ...
ARG PYTHON_IMAGE=registry.cn-beijing.aliyuncs.com/exe/python:3.10.13-slim-bullseye
FROM ${PYTHON_IMAGE}

# 内网可换成公司 PyPI 代理；拉不到 wheel 时退回纯 Python 的 pg8000（见 docs/DESIGN-pg-storage.md §9.2）
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    OV_CONSOLE_CONFIG=/app/config.json
#
# 部署时注入（环境变量优先于配置文件，见 src/core/ovclient.py）：
#   OV_ROOT_KEY        公司 OpenViking 的 root key          —— 必需
#   OV_CONSOLE_TOKEN   控制台管理接口口令（不写进仓库）      —— 必需
#   OV_DB_URL          PostgreSQL 连接串                    —— 必需
#   OV_SERVER_URL      覆盖 config.json 的 server_url       —— 可选
#   OV_ACCOUNT_ID      覆盖 config.json 的 account_id       —— 可选
#
# 建表不是应用自动做的：部署时先跑一次 `python scripts/init_db.py`（需要 DDL 权限），
# 应用启动只校验 schema_version，缺表会降级启动并在 /api/health 里说明原因。

WORKDIR /app

# 先复制代码再建目录：data 目录必须存在，挂 PVC 前的空挂载也不会丢
COPY app.py VERSION ./
COPY src ./src
COPY web ./web
COPY scripts ./scripts
COPY config.company.json ./config.json

RUN pip install --no-cache-dir -i ${PIP_INDEX_URL} \
      "psycopg[binary]>=3.2,<4" "psycopg_pool>=3.2,<4"

# 数据目录权限：平台常强制非 root 运行（实测效能平台用 uid=1000），
# 若 /app/data 属主是 root，写 sync.log 会 PermissionError 直接退出。
# 这里同时做两件事：属主给应用用户，并放宽到 0777 以兼容任意外部 uid。
RUN mkdir -p /app/data \
    && groupadd -g 10001 app \
    && useradd -u 10001 -g app -s /bin/bash -M app \
    && chown -R app:app /app \
    && chmod 0777 /app/data

USER 10001:10001

EXPOSE 8765

# 单进程：回流调度用进程内锁，禁止多副本（见 k8s/40-deployment.yaml 注释）。
# 账本已迁 PostgreSQL，多副本的技术前提具备，但 jobs 看板仍在内存，暂不放开。
CMD ["python", "app.py"]
