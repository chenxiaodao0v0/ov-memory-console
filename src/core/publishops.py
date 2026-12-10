"""写共享区（publish / ACL 收紧）。

从 ovclient.py 拆出，保证单文件 ≤ 700 行硬约束（原 715 行）。

以 Mixin 形式被 OVClient 继承。依赖符号由 ovclient 在模块尾部调用 bind() 注入，
避免 ovclient ↔ publishops 循环导入（与 aclops.py 同一套做法）。
"""

from __future__ import annotations

import hashlib
from typing import Any, Sequence

# ---- 由 ovclient 注入（模块尾部 bind 覆盖）----
OVError = None            # type: ignore[assignment]
raw_uri = None            # type: ignore[assignment]
category_of = None        # type: ignore[assignment]
slug_of = None            # type: ignore[assignment]
with_provenance = None    # type: ignore[assignment]


# 共享区的 ACL 目标：全员只读、目录 restricted
SHARE_READ_PRINCIPAL = "user:*"
SHARE_READ_LEVEL = "read"
SHARE_ACL_MODE = "restricted"


def bind(**symbols: Any) -> None:
    """由 ovclient 注入依赖符号。"""
    globals().update(symbols)


class PublishOpsMixin:
    """把个人记忆发布到共享区（`share/<user>/<category>/`）。"""

    def tighten_share_acl(self, target_root: str | None = None) -> dict[str, Any]:
        """手动收紧共享区权限（语义处理结束后重试用）。"""
        admin_key, admin_user = self.admin_key()
        root = (target_root or self.config.publish_root).rstrip("/")
        warning = self._ensure_shared_root(admin_key, root)
        return {"target_root": root, "admin_user": admin_user, "acl_warning": warning}

    def publish(self, user_id: str, uris: Sequence[str], target_root: str | None = None) -> dict[str, Any]:
        admin_key, admin_user = self.admin_key()
        root = (target_root or self.config.publish_root).rstrip("/")
        # 测试环境通常不需要只读约束，默认不碰 ACL，避免误改账号级权限。
        acl_warning = self._ensure_shared_root(admin_key, root) if self.config.share_readonly else None
        results = []
        for uri in uris:
            try:
                results.append(self._publish_one(admin_key, admin_user, user_id, uri, root))
            except OVError as exc:
                results.append({"src_uri": raw_uri(uri), "ok": False, "status": exc.status, "error": exc.message})
        # v0.5.3 起，目录在建立索引前无法设置 ACL；写入完成后补设一次。
        if self.config.share_readonly and acl_warning and any(item.get("ok") for item in results):
            acl_warning = self._apply_share_acl(admin_key, root)
        return {"target_root": root, "admin_user": admin_user, "acl_warning": acl_warning, "results": results}

    def _publish_one(self, admin_key: str, admin_user: str, user_id: str, uri: str, root: str) -> dict[str, Any]:
        src_uri = raw_uri(uri)
        content = self.read_content(user_id, src_uri)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        # 统一落到 share/<user>/<category>/：与分享、案例分享的目录约定保持一致
        target = f"{root}/{user_id}/{category_of(src_uri)}/{slug_of(src_uri)}.md"
        self.write_text(admin_key, target, with_provenance(content, user_id, src_uri, digest))
        return {
            "src_uri": src_uri,
            "target_uri": target,
            "ok": True,
            "src_hash": digest,
            "src_user": user_id,
            "synced_by": admin_user,
        }

    def _ensure_shared_root(self, admin_key: str, root: str) -> str | None:
        """建共享根目录并尝试设只读 ACL。返回告警文本（None 表示已收紧）。"""
        cached = self._shared_roots.get(root)
        if cached is None and root in self._shared_roots:
            return None
        self.mkdir(admin_key, root)
        # 上次没收紧成功则本次再试：语义处理持锁会持续数分钟，靠多次发布自愈。
        return self._apply_share_acl(admin_key, root)

    def _apply_share_acl(self, admin_key: str, root: str) -> str | None:
        """把共享根设为 restricted + 全员只读。失败只告警，不吞掉已发布的内容。"""
        if not self.acl_enabled():
            account_id = self.resolve_account()
            warning = (
                f"账号 {account_id} 未启用 ACL，共享区只能全员可写。请用 root key 开启："
                f'PATCH /api/v1/admin/accounts/{account_id}/settings  body {{"acl":{{"enabled":true}}}}'
            )
            self._shared_roots[root] = warning
            return warning
        try:
            self.set_acl(admin_key, root, [{"principal": SHARE_READ_PRINCIPAL, "level": SHARE_READ_LEVEL}],
                         SHARE_ACL_MODE)
        except OVError as exc:
            warning = f"未能收紧共享区权限（{exc.message}）：请确认账号已开启 ACL，否则全员可改写共享记忆"
            self._shared_roots[root] = warning
            return warning
        self._shared_roots[root] = None
        return None
