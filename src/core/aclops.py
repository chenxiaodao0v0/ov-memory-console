"""OpenViking ACL 与组（group）管理。

从 ovclient.py 拆出，保证单文件 ≤ 700 行硬约束。

以 Mixin 形式被 OVClient 继承。依赖符号由 ovclient 在模块尾部调用 bind() 注入，
避免 ovclient ↔ aclops 循环导入。
"""

from __future__ import annotations

import time
from typing import Any

# ---- 由 ovclient 注入（模块尾部 bind 覆盖）----
OVError = None            # type: ignore[assignment]
raw_uri = None            # type: ignore[assignment]
_is_busy = None           # type: ignore[assignment]
ANONYMOUS_STATUS = 0
NOT_FOUND_STATUS = 404
DELETE_RETRY_DELAY_SECONDS = 3.0
ACL_TARGET_ATTEMPTS = 8
ACL_TARGET_RETRY_SECONDS = 2.0
ACL_PROBE_FILENAME = ".acl-probe.md"
ACL_SET_ATTEMPTS = 6


def bind(**symbols: Any) -> None:
    """由 ovclient 调用，注入本模块需要的符号。"""
    globals().update(symbols)


class AclOpsMixin:
    """目录 ACL、账号 ACL 开关、组管理。"""

    # ---- 目录与 ACL ----

    def mkdir(self, key: str, uri: str) -> None:
        """建目录（幂等：已存在视为成功）。"""
        try:
            self._request("POST", "/api/v1/fs/mkdir", key, body={"uri": raw_uri(uri)})
        except OVError as exc:
            # 409 CONFLICT = 已存在，属正常情形
            if exc.status in (409, 400):
                return
            raise

    def ensure_acl_target(self, admin_key: str, uri: str, attempts: int = ACL_TARGET_ATTEMPTS) -> None:
        """确保目录已有索引上下文记录，否则 set_acl 会报
        "ACL target has no context record; index it first"。

        做法：目录为空时先写一个占位文件触发索引，再轮询直到 ACL 可读。
        """
        target = raw_uri(uri).rstrip("/")
        probe = f"{target}/{ACL_PROBE_FILENAME}"
        wrote_probe = False
        for attempt in range(attempts):
            try:
                self.get_acl(admin_key, target)
                return
            except OVError as exc:
                if "no context record" not in (exc.message or ""):
                    raise
            if not wrote_probe:
                try:
                    self.write_text(admin_key, probe, "probe for acl target indexing\n")
                    wrote_probe = True
                except OVError:
                    pass
            time.sleep(ACL_TARGET_RETRY_SECONDS * (attempt + 1))
        if wrote_probe:
            try:
                self.delete_path(admin_key, probe)
            except OVError:
                pass
        raise OVError(ANONYMOUS_STATUS, f"目录索引未就绪，无法设置 ACL: {target}")

    def set_acl(self, key: str, uri: str, entries: list[dict[str, str]], acl_mode: str = "restricted") -> dict[str, Any]:
        """设置目录 ACL。只有 admin 角色能设（has_implicit_manage）。

        语义处理持 pathlock 时会被拒（"lock acquire timed out"），这里单独重试，
        与 delete_path 同理——刚写完文件的目录马上设 ACL 很容易撞上。
        """
        body = {"uri": raw_uri(uri), "acl_mode": acl_mode, "entries": entries}
        last: OVError | None = None
        for attempt in range(ACL_SET_ATTEMPTS):
            try:
                return self._request("PUT", "/api/v1/acl", key, body=body)
            except OVError as exc:
                if not _is_busy(exc):
                    raise
                last = exc
                time.sleep(DELETE_RETRY_DELAY_SECONDS * (attempt + 1))
        raise last or OVError(ANONYMOUS_STATUS, "设置 ACL 失败：目录持续被占用")

    def get_acl(self, key: str, uri: str) -> dict[str, Any]:
        return self._request("GET", "/api/v1/acl", key, params={"uri": raw_uri(uri)}) or {}

    def acl_enabled(self) -> bool:
        """账号是否开启 ACL。未开启时 ACL 完全不生效，团队隔离无从谈起。"""
        account_id = self.resolve_account()
        try:
            payload = self._request("GET", f"/api/v1/admin/accounts/{account_id}/settings", self.config.root_key)
        except OVError:
            return False
        acl = ((payload or {}).get("settings") or {}).get("acl") or {}
        return bool(acl.get("enabled"))

    def ensure_acl_enabled(self) -> bool:
        """开启账号 ACL 开关（幂等）。返回是否由本次调用开启。"""
        if self.acl_enabled():
            return False
        account_id = self.resolve_account()
        self._request(
            "PATCH",
            f"/api/v1/admin/accounts/{account_id}/settings",
            self.config.root_key,
            body={"acl": {"enabled": True}},
        )
        return True

    def set_account_acl(self, enabled: bool) -> bool:
        """显式开关账号 ACL（root key）。返回设置后的状态。"""
        account_id = self.resolve_account()
        self._request(
            "PATCH",
            f"/api/v1/admin/accounts/{account_id}/settings",
            self.config.root_key,
            body={"acl": {"enabled": bool(enabled)}},
        )
        return self.acl_enabled()

    # ---- 组管理（root key）----

    def create_group(self, group_id: str) -> None:
        account_id = self.resolve_account()
        try:
            self._request(
                "POST", f"/api/v1/admin/accounts/{account_id}/groups", self.config.root_key, body={"group_id": group_id}
            )
        except OVError as exc:
            if exc.status in (409, 400):
                return
            raise

    def add_group_member(self, group_id: str, user_id: str) -> None:
        """把用户加入组。

        不同版本形态不同，按顺序尝试：
        - 0.5.2（本地）：PUT .../groups/{gid}/members/{user}，无 body
        - 0.5.3（公司）：PUT .../groups/{gid}/members，body {"user_ids": [...]}
          子路径形式在 0.5.3 上返回 405，故失败后回退到批量形式。
        """
        account_id = self.resolve_account()
        base = f"/api/v1/admin/accounts/{account_id}/groups/{group_id}/members"
        try:
            self._request("PUT", f"{base}/{user_id}", self.config.root_key)
            return
        except OVError as exc:
            # 405/404 表示该路径不被支持，改用批量接口
            if exc.status not in (405, 404, 400):
                raise
        self._request("PUT", base, self.config.root_key, body={"user_ids": [user_id]})

    def remove_group_member(self, group_id: str, user_id: str) -> None:
        account_id = self.resolve_account()
        try:
            self._request(
                "DELETE", f"/api/v1/admin/accounts/{account_id}/groups/{group_id}/members/{user_id}", self.config.root_key
            )
        except OVError as exc:
            if exc.status == NOT_FOUND_STATUS:
                return
            raise

    def delete_group(self, group_id: str) -> None:
        account_id = self.resolve_account()
        try:
            self._request("DELETE", f"/api/v1/admin/accounts/{account_id}/groups/{group_id}", self.config.root_key)
        except OVError as exc:
            if exc.status == NOT_FOUND_STATUS:
                return
            raise

    def list_group_members(self, group_id: str) -> list[str]:
        account_id = self.resolve_account()
        payload = self._request(
            "GET", f"/api/v1/admin/accounts/{account_id}/groups/{group_id}/members", self.config.root_key
        )
        return list((payload or {}).get("members") or [])

    def list_groups(self) -> list[dict[str, Any]]:
        """列出账号下的组，供 ACL 面板做下拉选择。

        服务端返回的 result 直接是数组：[{group_id, member_count}]（空账号为 []）。
        """
        account_id = self.resolve_account()
        payload = self._request("GET", f"/api/v1/admin/accounts/{account_id}/groups", self.config.root_key)
        # result 可能是数组，也可能被包装成 {groups: [...]}，两种都兼容
        raw = payload if isinstance(payload, list) else (payload or {}).get("groups") or []
        result: list[dict[str, Any]] = []
        for item in raw:
            if isinstance(item, str):
                result.append({"group_id": item, "members": [], "member_count": 0})
                continue
            if not isinstance(item, dict):
                continue
            group_id = str(item.get("group_id") or "")
            if not group_id:
                continue
            members = [str(m) for m in (item.get("members") or [])]
            result.append({
                "group_id": group_id,
                "members": members,
                "member_count": int(item.get("member_count") or len(members)),
            })
        return result
