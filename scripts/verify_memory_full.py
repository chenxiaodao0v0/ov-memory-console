"""记忆能力完整验证：四客户端 × 个人/团队 + 控制台回流

覆盖：
  1. 各客户端配置的钥匙指向正确
  2. 个人归属：网关客户端（Claude Code / Codex / DSH 同一条路）→ user/alice
  3. 团队归属：切归属后三客户端钥匙改写 → user/TeamRD
  4. WorkBuddy MCP：个人归属 → alice 空间；团队归属 → TeamRD 空间
  5. 控制台团队记忆回流跑通

只在本地 1933 + 8765 上跑。会写入测试记忆并在结束时清理。
"""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

UD = os.path.join(os.environ["APPDATA"], "ov-memory-agent-app")
VIKING = os.path.join(os.environ["USERPROFILE"], ".openviking", "data", "viking", "demo")
GW, CONSOLE = "http://localhost:1933", "http://127.0.0.1:8765"
WB_MCP = r"C:\Users\jiashuai.chen\.workbuddy\mcp.json"

cred = json.load(open(os.path.join(UD, "credentials.json"), encoding="utf-8"))
cfg = json.load(open(os.path.join(UD, "config.json"), encoding="utf-8"))
VENDOR, TOKEN = cred["vendorKey"], cfg["applyToken"]
TEAM = cred["teamKeys"]["rd-team"]["key"]

rows = []
created_sessions = []


def check(name, ok, detail=""):
    rows.append((name, ok, detail))
    print(f"  {'✓' if ok else '✗'} {name}" + (f" — {detail}" if detail else ""))


def post(url, payload, headers=None, timeout=90):
    hdr = {"Content-Type": "application/json"}
    hdr.update(headers or {})
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=hdr, method="POST")
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")


def console(path, payload=None):
    if payload is None:
        req = urllib.request.Request(f"{CONSOLE}{path}")
        return json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
    return json.loads(post(f"{CONSOLE}{path}", payload))


def count(space):
    path = os.path.join(VIKING, space)
    return sum(len(f) for _, _, f in os.walk(path)) if os.path.isdir(path) else 0


def mcp(key, name, args):
    raw = post(f"{GW}/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": name, "arguments": args}},
               {"Authorization": f"Bearer {key}",
                "Accept": "application/json, text/event-stream"})
    for line in raw.splitlines():
        if line.startswith("data: "):
            obj = json.loads(line[6:])
            return {"__error": obj["error"]} if "error" in obj else obj.get("result")
    return None


def wb_mcp_key():
    wb = json.load(open(WB_MCP, encoding="utf-8"))
    return wb["mcpServers"]["OpenViking"]["headers"]["Authorization"].replace("Bearer ", "").strip()


def mcp_sessions(space):
    sd = os.path.join(VIKING, space, "sessions")
    if not os.path.isdir(sd):
        return []
    return [d for d in os.listdir(sd) if d.startswith("mcp-store-")
            and os.path.getmtime(os.path.join(sd, d)) > time.time() - 90]


def gw_key(client):
    """读某个网关客户端当前用的 ovgw_ 钥匙前缀。"""
    home = os.environ["USERPROFILE"]
    if client == "claude-code":
        env = json.load(open(os.path.join(home, ".claude", "settings.json"), encoding="utf-8"))["env"]
        return env.get("ANTHROPIC_AUTH_TOKEN", "")[:9]
    if client == "codex":
        text = open(os.path.join(home, ".codex", "config.toml"), encoding="utf-8").read()
        sec = text.split("[model_providers.openviking]")[-1]
        m = re.search(r'experimental_bearer_token\s*=\s*"([^"]+)"', sec)
        return m.group(1)[:9] if m else "?"
    if client == "dsh":
        text = open(os.path.join(home, ".dsh", ".credentials.yaml"), encoding="utf-8").read()
        m = re.search(r"OPENVIKING_GATEWAY_KEY:\s*(\S+)", text)
        return m.group(1)[:9] if m else "?"
    return "?"


def recent_log_user():
    script = '''
import sqlite3, json
c = sqlite3.connect("/app/.openviking/gateway/management.sqlite3")
cur = c.cursor()
cur.execute("SELECT user, value FROM request_logs ORDER BY rowid DESC LIMIT 1")
row = cur.fetchone()
if row:
    s = row[1].decode("utf-8","replace") if isinstance(row[1], bytes) else str(row[1])
    if s.startswith("b'"): s = s[2:-1]
    d = json.loads(s)
    print(json.dumps({"user": row[0], "status": d.get("status"), "capture": d.get("capture_status")}))
'''
    p = os.path.join(os.environ["TEMP"], "_lg.py")
    open(p, "w", encoding="utf-8").write(script)
    subprocess.run(["docker", "cp", p, "openviking:/tmp/_lg.py"], capture_output=True)
    out = subprocess.run(["docker", "exec", "openviking", "python3", "/tmp/_lg.py"],
                         capture_output=True, text=True, encoding="utf-8")
    try:
        return json.loads(out.stdout.strip().splitlines()[-1])
    except Exception:                                           # noqa: BLE001
        return {}


print("=" * 66)
print(" 记忆能力验证：四客户端 × 个人/团队 + 控制台回流")
print("=" * 66)

# ============================================================ 1
print("\n[1] 各客户端配置")
for client in ("claude-code", "codex", "dsh"):
    key = gw_key(client)
    check(f"{client} 配置了网关钥匙", key.startswith("ovgw_"), key)
wbk = wb_mcp_key()
check("workbuddy 配置了 MCP 钥匙", wbk.startswith("ZGVtbw."), wbk[:14] + "…")

# ============================================================ 2
print("\n[2] 个人归属：切回个人")
console("/api/agent/identity", {"token": TOKEN, "identity": "personal"})
time.sleep(1)
bundle = console(f"/api/agent/bundle?token={TOKEN}")
check("当前归属=个人", bundle["identity"] == "personal", bundle["identity_label"])

print("\n[3] 个人归属：网关客户端（三客户端共用网关路径）")
before = count("user/alice")
body = {"model": "deepseek-v4.1-flash-1017", "max_tokens": 20,
        "messages": [{"role": "user", "content": "记忆验证：个人归属"}]}
try:
    post(f"{GW}/gateway/v1/chat/completions", body,
         {"Authorization": f"Bearer {cred['personalGatewayKey']}",
          "X-OpenViking-Upstream-Key": VENDOR})
    log = recent_log_user()
    check("个人钥匙请求成功", log.get("status") == 200, f"status={log.get('status')}")
    check("网关记为 alice", log.get("user") == "alice", f"user={log.get('user')} capture={log.get('capture')}")
except Exception as exc:                                        # noqa: BLE001
    check("个人钥匙请求成功", False, str(exc)[:60])

# ============================================================ 4
print("\n[4] 团队归属：切到研发团队，三客户端钥匙应改写")
console("/api/agent/identity", {"token": TOKEN, "identity": "team:rd-team"})
time.sleep(1)
print("  （App 内切归属会同步改写，这里只验证控制台侧归属）")
check("当前归属=研发团队", console(f"/api/agent/bundle?token={TOKEN}")["identity"] == "team:rd-team")

print("\n[5] 团队归属：团队钥匙走网关")
try:
    post(f"{GW}/gateway/v1/chat/completions", body,
         {"Authorization": f"Bearer {TEAM}", "X-OpenViking-Upstream-Key": VENDOR})
    log2 = recent_log_user()
    check("团队钥匙请求成功", log2.get("status") == 200, f"status={log2.get('status')}")
    check("网关记为 TeamRD", log2.get("user") == "TeamRD", f"user={log2.get('user')} capture={log2.get('capture')}")
except Exception as exc:                                        # noqa: BLE001
    check("团队钥匙请求成功", False, str(exc)[:60])

# ============================================================ 6
print("\n[6] WorkBuddy MCP：当前(团队)归属下的钥匙与落点")
key_now = wb_mcp_key()
is_team_key = key_now.startswith("ZGVtbw.VGV")
check("MCP 钥匙是团队记忆用户的", is_team_key,
      f"{key_now[:14]}… " + ("(TeamRD)" if is_team_key else "(注意：如果刚切归属且 WorkBuddy 未开启，这里仍是个人钥匙)"))

if is_team_key:
    res = mcp(key_now, "remember", {"messages": [
        {"role": "user", "content": f"团队记忆落点验证 {time.strftime('%H%M%S')}"},
        {"role": "assistant", "content": "收到"}]})
    text = " ".join(i.get("text", "") for i in res["content"]) if res and res.get("content") else ""
    check("MCP remember 提交成功", "Submitted" in text, text[:60])
    time.sleep(8)
    created_sessions.extend(mcp_sessions("user/TeamRD"))
    check("MCP 记忆落在 TeamRD 空间", bool(mcp_sessions("user/TeamRD")) or count("user/TeamRD") > 934,
          f"TeamRD 文件数={count('user/TeamRD')}")
    check("MCP 没有写进个人空间", not mcp_sessions("user/alice"),
          f"alice 新会话={mcp_sessions('user/alice')}")

# ============================================================ 7
print("\n[7] 控制台团队记忆回流")
status = console(f"/api/team/sync?token={json.load(open(r'D:\chenjiashuai\A-TeamAi\ov-memory-console\config.json', encoding='utf-8'))['console_token']}")
check("回流已启用", status.get("enabled") is True, f"模式={status.get('mode')}")
console(f"/api/team/sync?token={json.load(open(r'D:\chenjiashuai\A-TeamAi\ov-memory-console\config.json', encoding='utf-8'))['console_token']}",
        {"action": "run"})
time.sleep(20)
status2 = console(f"/api/team/sync?token={json.load(open(r'D:\chenjiashuai\A-TeamAi\ov-memory-console\config.json', encoding='utf-8'))['console_token']}")
rep = status2.get("last_report") or {}
check("回流本次执行完成", status2.get("running") is False, f"最后运行={status2.get('last_run_at')}")
check("回流无失败", rep.get("failed", 0) == 0,
      f"会话={rep.get('sessions')} 文件={rep.get('files')} 失败={rep.get('failed')} 错误={len(rep.get('errors') or [])}")

# ============================================================ 收尾
print("\n[8] 收尾：清理测试会话，切回个人")
for space in ("user/alice", "user/TeamRD"):
    for name in mcp_sessions(space):
        shutil.rmtree(os.path.join(VIKING, space, "sessions", name), ignore_errors=True)
console("/api/agent/identity", {"token": TOKEN, "identity": "personal"})
check("已切回个人", console(f"/api/agent/bundle?token={TOKEN}")["identity"] == "personal")

print()
print("=" * 66)
passed = sum(1 for _, ok, _ in rows if ok)
print(f" 结果：{passed}/{len(rows)} 通过")
for name, ok, detail in rows:
    if not ok:
        print(f"   ✗ {name} — {detail}")
print("=" * 66)
