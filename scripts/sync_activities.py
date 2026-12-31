"""P4 活动/政策同步脚本：触发 Java 读取本地 Markdown → 写 MySQL 活动表 + kb_document → 重建/清理 PG 切片。

用法（在仓库根目录执行）：
    ai-service-python\\.venv\\Scripts\\python.exe scripts\\sync_activities.py
    # 定时轮询（默认 5 分钟，可手动触发）：
    ai-service-python\\.venv\\Scripts\\python.exe scripts\\sync_activities.py --loop --interval 300

说明：
- 解析、校验、内容 hash/版本对比、失败日志由 Java `POST /internal/v1/activities/sync` 完成（Python 不直连 MySQL）；
- 随后复用 ingest_kb.sync_documents：PUBLISHED 活动说明增量入库，过期/下架（ARCHIVED）活动切片自动清理；
- Markdown 目录默认 `content/activities`（Java 配置 ACTIVITY_CONTENT_DIR）。
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import psycopg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "ai-service-python"))
sys.path.insert(0, str(ROOT / "scripts"))

from app.config import Settings  # noqa: E402
from ingest_kb import signed_headers, sync_documents  # noqa: E402


def trigger_sync(client: httpx.Client, settings: Settings) -> dict[str, Any]:
    url = settings.java_internal_base_url.rstrip("/") + "/internal/v1/activities/sync"
    request_id = str(uuid.uuid4())
    response = client.post(url, content=b"", headers=signed_headers(settings, request_id, b""))
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != "OK":
        raise RuntimeError(f"活动同步失败: {payload}")
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def run_once() -> int:
    settings = Settings()
    with httpx.Client(timeout=30.0) as client, psycopg.connect(**settings.pg_kwargs()) as conn:
        result = trigger_sync(client, settings)
        print(
            "[sync-activities] java sync: scanned={scanned} created={created} updated={updated} "
            "unchanged={unchanged} failed={failed} archived={archived} docsChanged={docsChanged}".format(
                scanned=result.get("scanned", 0),
                created=result.get("created", 0),
                updated=result.get("updated", 0),
                unchanged=result.get("unchanged", 0),
                failed=result.get("failed", 0),
                archived=result.get("archived", 0),
                docsChanged=result.get("docsChanged") or [],
            )
        )
        for error in result.get("errors") or []:
            print(f"[sync-activities] sync error: {error}", file=sys.stderr)
        stats = sync_documents(client, settings, conn)
        print(
            "[sync-activities] pg index: indexed={indexed} skipped={skipped} removed={removed} "
            "failed={failed}".format(**stats)
        )
        total_failed = int(result.get("failed") or 0) + int(stats.get("failed") or 0)
        return 1 if total_failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="ShopMind 活动/政策 Markdown 同步与 RAG 重建")
    parser.add_argument("--loop", action="store_true", help="循环执行（定时同步）")
    parser.add_argument("--interval", type=int, default=300, help="循环间隔秒数，默认 300（5 分钟）")
    args = parser.parse_args()
    if not args.loop:
        return run_once()
    interval = max(10, args.interval)
    print(f"[sync-activities] loop mode, interval={interval}s")
    while True:
        try:
            run_once()
        except Exception as exc:  # noqa: BLE001 - 单轮失败不退出循环
            print(f"[sync-activities] run failed: {exc}", file=sys.stderr)
        time.sleep(interval)


if __name__ == "__main__":
    raise SystemExit(main())
