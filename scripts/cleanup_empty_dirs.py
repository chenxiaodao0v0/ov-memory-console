"""清理空目录：项目下的 cards/ 与根部的 products/。

只删**确认为空**的目录：先列子节点，0 个才删；非空一律跳过并报告。
"""

import sys

sys.path.insert(0, ".")

from src.core.ovclient import OVClient, OVError, load_config
from src.domain.tenantmem.projects import (
    PRODUCTS_ROOT, list_projects, project_uri,
)


def clean(client: OVClient, label: str) -> None:
    key, admin = client.admin_key()
    print(f"\n=== {label}（服务端 {client.config.server_url}，身份 {admin}）===")

    try:
        projects = list_projects(client, key)
    except OVError as exc:
        print(f"  列项目失败：{exc.status} {exc.message}")
        return

    for project in projects:
        pid = project["project_id"]
        target = project_uri(pid, "cards")
        try:
            nodes = client.list_tree(key, target)
        except OVError as exc:
            if exc.status == 404:
                print(f"  {pid}: 没有 cards/")
            else:
                print(f"  {pid}: 读 cards/ 失败 {exc.status}")
            continue
        children = [n for n in nodes if isinstance(n, dict)]
        if children:
            print(f"  {pid}: cards/ 非空（{len(children)} 项），跳过 —— 需要人工确认")
            continue
        try:
            client.delete_path(key, target, recursive=True)
            print(f"  {pid}: 已删除空目录 cards/")
        except OVError as exc:
            print(f"  {pid}: 删除失败 {exc.status} {exc.message[:60]}")

    try:
        nodes = client.list_tree(key, PRODUCTS_ROOT)
    except OVError as exc:
        if exc.status == 404:
            print(f"  产品空间：{PRODUCTS_ROOT} 不存在（无需处理）")
        else:
            print(f"  产品空间：读失败 {exc.status} {exc.message}")
        return
    children = [n for n in nodes if isinstance(n, dict)]
    if children:
        print(f"  产品空间：非空（{len(children)} 项），跳过 —— 需要人工确认")
        return
    try:
        client.delete_path(key, PRODUCTS_ROOT, recursive=True)
        print(f"  产品空间：已删除空目录 {PRODUCTS_ROOT}")
    except OVError as exc:
        print(f"  产品空间：删除失败 {exc.status} {exc.message[:60]}")


def main() -> None:
    # 本地
    local = OVClient(load_config())
    clean(local, "本地环境")

    # 公司：走环境变量，root key 从 key-inventory 读
    import os

    company = OVClient(load_config())
    if not os.environ.get("OV_SERVER_URL"):
        print("\n（未设置 OV_SERVER_URL，跳过公司环境）")
        return
    clean(company, "公司环境")


if __name__ == "__main__":
    main()
