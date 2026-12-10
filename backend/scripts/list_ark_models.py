"""拉取火山方舟账号下可见的模型清单（只读，不产生费用）。

用途：当某个模型 ID 报 `ModelNotOpen` / `InvalidEndpointOrModel.NotFound` 时，
用本脚本确认账号实际能看到哪些模型（尤其是视频 doubao-seedance-*、图片 doubao-seedream-*），
不必在控制台里来回翻页。

用法::

    cd backend
    PYTHONPATH=src .venv/Scripts/python.exe scripts/list_ark_models.py            # 查视频
    PYTHONPATH=src .venv/Scripts/python.exe scripts/list_ark_models.py --service image
    PYTHONPATH=src .venv/Scripts/python.exe scripts/list_ark_models.py --all      # 不过滤

脚本只读：解密配置里的 Key 用于一次 GET /api/v3/models，不落盘、不回显明文。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

import httpx
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.security import InvalidTokenError, decrypt_secret
from app.models.config import AIServiceConfig

# 各服务类型对应的模型 ID 关键字，用于把清单收敛成可读的几行
KEYWORDS: dict[str, str] = {
    "video": "seedance",
    "image": "seedream",
    "text": "doubao-seed",
}


async def load_key(service: str) -> tuple[str, str]:
    """取默认（其次 priority 最高）的 ark 配置，返回 (base_url, 明文 key)。

    Args:
        service: 服务类型 video / image / text。

    Returns:
        (base_url, api_key) 二元组。

    Raises:
        SystemExit: 找不到 ark 配置，或密文无法解密。
    """
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(AIServiceConfig)
                .where(
                    AIServiceConfig.service_type == service,
                    AIServiceConfig.provider == "ark",
                )
                .order_by(AIServiceConfig.is_default.desc(), AIServiceConfig.priority.desc())
            )
        ).scalars().all()

    if not rows:
        sys.exit(f"没有找到 service_type={service!r} provider='ark' 的配置")

    cfg = rows[0]
    try:
        key = decrypt_secret(cfg.api_key)
    except (InvalidTokenError, Exception) as exc:  # noqa: BLE001 - 明确告知而不是抛栈
        sys.exit(f"配置 id={cfg.id} 的 Key 解密失败：{exc}")
    return cfg.base_url.rstrip("/"), key


async def main() -> None:
    """入口：拉 /models 并按关键字过滤打印。"""
    parser = argparse.ArgumentParser(description="列出方舟账号可见模型")
    parser.add_argument("--service", default="video", choices=sorted(KEYWORDS), help="服务类型")
    parser.add_argument("--all", action="store_true", help="不做关键字过滤")
    args = parser.parse_args()

    base_url, key = await load_key(args.service)
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.get(
            f"{base_url}/models",
            headers={"Authorization": f"Bearer {key}"},
        )

    if resp.status_code != 200:
        sys.exit(f"HTTP {resp.status_code}: {resp.text[:400]}")

    payload = resp.json()
    items = payload.get("data", payload if isinstance(payload, list) else [])
    ids = sorted({str(it.get("id", it)) for it in items})

    keyword = None if args.all else KEYWORDS[args.service]
    hit = [i for i in ids if keyword and keyword in i] if keyword else ids

    print(f"endpoint: {base_url}  service: {args.service}  可见模型总数: {len(ids)}")
    print(f"关键字 {keyword!r} 命中 {len(hit)} 个:")
    if not hit:
        print("  （无）该账号看不到此类模型 —— 需在方舟控制台「开通管理」里先开通")
    for model_id in hit:
        print(f"  - {model_id}")

    if ids and not hit:
        print("\n全部可见模型（前 30）:")
        for model_id in ids[:30]:
            print(f"  - {model_id}")


if __name__ == "__main__":
    asyncio.run(main())
