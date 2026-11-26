"""Jev sidecar：把 Laya 引擎包装成常驻 HTTP 服务。

**为什么需要这一层**：Laya 是 Python 库（`agent.predict`），不是服务。
每次 `docker run` 都要重新加载 1.6GB 模型、冷启动 5 秒，全量扫记忆不可接受。
所以起一个常驻进程，模型只加载一次，对外暴露与官方 TypeSafe Jev 一致的接口，
控制台那边就当「调用一个远程决策服务」来用。

**接口刻意与官方一致**：
    POST /v1/systemone
    Authorization: Bearer <key>   （可选，设置了 JEV_API_KEY 才校验）
    {"state": ..., "model": "jev-latest", "questions": {...}}
    → {"model": ..., "answers": {...}, "usage": {...}}

这样将来换回官方 Jev，只改 base_url 和 key，调用侧一行不动。

**并发**：torch 推理共用同一个模型实例，实测在 CPU 上并行跑没有收益还争抢线程，
所以用一把锁串行化推理，请求排队而不是互相踩。需要吞吐就多起几个容器。

启动（在容器内）：
    LAYA_MODEL_PATH=/…/multilingual JEV_PORT=8788 python /svc/jev_server.py
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SUPPORTED_TYPES = ("choice", "noul", "score")
DEFAULT_MODEL_NAME = "laya-rl-agent"


def _log(message: str) -> None:
    print(f"[jev] {message}", file=sys.stderr, flush=True)


class Engine:
    """惰性加载一次模型，之后所有请求复用。"""

    def __init__(self) -> None:
        self.model_path = os.environ.get("LAYA_MODEL_PATH", "").strip()
        self.device = os.environ.get("LAYA_DEVICE", "cpu").strip() or "cpu"
        self._agent: Any = None
        self._lock = threading.Lock()
        self.loaded_at = 0.0

    def load(self) -> None:
        if self._agent is not None:
            return
        if not self.model_path:
            raise RuntimeError(
                "缺少 LAYA_MODEL_PATH：镜像里权重在 snapshots/<sha>/multilingual/ 下，"
                "要指到这一层，指到上一级会报 does not contain 'rl_agent_config.json'"
            )
        from laya import load as laya_load

        started = time.time()
        self._agent = laya_load(self.model_path, device=self.device)
        self.loaded_at = time.time()
        _log(f"模型已加载 {time.time() - started:.1f}s device={self.device}")

    def predict(self, state: Any, questions: dict) -> dict:
        self.load()
        with self._lock:                      # 模型实例不是线程安全的，串行推理
            return self._agent.predict(state, questions)


def _validate(questions: Any) -> str:
    """按官方约定做最小校验，错误信息要能直接看出怎么改。"""
    if not isinstance(questions, dict) or not questions:
        return "questions 必须是非空对象：{名称: 问题}"
    for name, question in questions.items():
        if not isinstance(question, dict):
            return f"问题 {name} 必须是对象"
        kind = question.get("type")
        if kind not in SUPPORTED_TYPES:
            return (f"问题 {name} 的 type 必须是 {'/'.join(SUPPORTED_TYPES)}；"
                    f"本服务不提供 box 原语")
        if kind in ("choice", "score") and not question.get("criteria"):
            return f"问题 {name}（{kind}）必须有 criteria"
        if kind == "noul" and not question.get("instructions") and not question.get("criteria"):
            return f"问题 {name}（noul）至少要有 instructions 或 criteria"
    return ""


class Handler(BaseHTTPRequestHandler):
    engine: Engine | None = None
    api_key = ""
    server_version = "jev-sidecar/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:      # 安静一点，别刷屏
        return

    # ---------- 基础 ----------

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str, kind: str = "invalid_request") -> None:
        self._json(status, {"error": {"message": message, "type": kind}})

    def _authorized(self) -> bool:
        if not self.api_key:
            return True
        header = self.headers.get("Authorization", "")
        return header == f"Bearer {self.api_key}"

    # ---------- 路由 ----------

    def do_GET(self) -> None:                                  # noqa: N802
        path = self.path.split("?")[0]
        if path in ("/health", "/healthz"):
            engine = self.engine
            self._json(200, {
                "ok": engine is not None and engine._agent is not None,
                "model": DEFAULT_MODEL_NAME,
                "device": getattr(engine, "device", ""),
                "loaded_at": getattr(engine, "loaded_at", 0.0),
            })
            return
        if path == "/v1/models":
            self._json(200, {"models": [{
                "name": DEFAULT_MODEL_NAME,
                "description": "Laya System One 决策引擎（CPU 多语），由 sidecar 包装",
                "release_date": "2026-11-25",
            }]})
            return
        self._error(404, f"没有这个路径：{path}", "not_found")

    def do_POST(self) -> None:                                 # noqa: N802
        path = self.path.split("?")[0]
        if path != "/v1/systemone":
            self._error(404, f"没有这个路径：{path}", "not_found")
            return
        if not self._authorized():
            self._error(401, "认证失败：Authorization 应为 Bearer <JEV_API_KEY>",
                        "authentication_error")
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._error(400, "请求体不是合法 JSON")
            return
        if not isinstance(payload, dict):
            self._error(400, "请求体必须是 JSON 对象")
            return
        if payload.get("state") is None:
            self._error(400, "缺少 state")
            return
        problem = _validate(payload.get("questions"))
        if problem:
            self._error(400, problem)
            return

        started = time.time()
        try:
            result = self.engine.predict(payload["state"], payload["questions"])
        except Exception as exc:                               # noqa: BLE001
            _log(f"推理失败：{type(exc).__name__}: {exc}")
            self._error(500, f"推理失败：{type(exc).__name__}", "internal_error")
            return

        if not isinstance(result, dict) or "answers" not in result:
            self._error(500, "引擎返回了非预期结构", "internal_error")
            return

        result.setdefault("model", DEFAULT_MODEL_NAME)
        usage = result.setdefault("usage", {})
        if isinstance(usage, dict):
            usage["latency_ms"] = int((time.time() - started) * 1000)
        self._json(200, result)


def _warmup(engine: Engine) -> None:
    """加载后先跑一次假请求把推理路径焐热。

    **这一步不能省**：实测容器刚起来时第一次推理要 5.8 秒，而且**结果会偏**
    —— 同一条「安踏陪练」记忆，首次判成 fuyao（0.47），预热之后再判就是
    anta（0.99）。如果不预热，第一条落到规则引擎里的记忆可能是错的，
    而它会带着错的归属写进目录、配上 ACL，事后很难发现。
    """
    probe_state = {"title": "预热", "summary": "这是一条用于预热的占位内容"}
    probe_questions = {
        "probe": {"type": "choice", "instructions": "这段内容属于哪一类？",
                  "criteria": {"a": "占位内容", "b": "其他内容"}},
        "probe_noul": {"type": "noul", "instructions": "这段内容是否是占位内容？"},
    }
    started = time.time()
    engine.predict(probe_state, probe_questions)
    _log(f"预热完成 {time.time() - started:.1f}s")


def main() -> int:
    engine = Engine()
    try:
        engine.load()
        _warmup(engine)
    except Exception as exc:                                   # noqa: BLE001
        _log(f"启动失败：{type(exc).__name__}: {exc}")
        return 1
    Handler.engine = engine
    Handler.api_key = os.environ.get("JEV_API_KEY", "").strip()
    port = int(os.environ.get("JEV_PORT", "8788"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    _log(f"监听 :{port}  认证={'开启' if Handler.api_key else '关闭'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _log("收到中断，退出")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
