"""单独执行与服务启动相同的幂等初始化。"""

import asyncio

from app.core.database import AsyncSessionLocal, engine, init_db
from app.core.seed import seed_defaults


async def seed() -> None:
    """为指定的 SQLite 库补齐表、默认预设和提示词绑定。"""
    try:
        await init_db()
        async with AsyncSessionLocal.begin() as session:
            await seed_defaults(session)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
