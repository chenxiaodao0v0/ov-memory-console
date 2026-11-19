# ov-memory-console 容器镜像
#
# 只用 Python 标准库（见 pyproject.toml：dependencies = []），所以不需要装依赖。
# 数据落在 /app/data（SQLite + 审计日志），K8s 里挂 PVC；配置从 /app/config.json 读。
# 基础镜像可覆盖：公司内网通常是镜像代理或私有 registry
#   docker build --build-arg PYTHON_IMAGE=<registry>/library/python:3.10-slim -t ...
ARG PYTHON_IMAGE=registry.cn-beijing.aliyuncs.com/exe/python:3.10.13-slim-bullseye
FROM ${PYTHON_IMAGE}

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    OV_CONSOLE_CONFIG=/app/config.json
#
# 部署时注入（环境变量优先于配置文件，见 src/core/ovclient.py）：
#   OV_ROOT_KEY        公司 OpenViking 的 root key          —— 必需
#   OV_CONSOLE_TOKEN   控制台管理接口口令（不写进仓库）      —— 必需
#   OV_SERVER_URL      覆盖 config.json 的 server_url       —— 可选
#   OV_ACCOUNT_ID      覆盖 config.json 的 account_id       —— 可选
#
# 有状态：SQLite 落在 /app/data，平台必须给它挂持久卷，且副本数固定 1。

WORKDIR /app

# 先复制代码再建目录：data 目录必须存在，挂 PVC 前的空挂载也不会丢
COPY app.py VERSION ./
COPY src ./src
COPY web ./web
COPY config.company.json ./config.json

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

# 单进程：SQLite 单写者 + 进程内 running 锁，禁止多副本（见 k8s/40-deployment.yaml 注释）
CMD ["python", "app.py"]
