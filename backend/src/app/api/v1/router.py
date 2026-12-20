"""v1 路由汇总：新增接口只需在此 include 一次。"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    agent,
    assets,
    compose,
    dramas,
    episodes,
    health,
    imports,
    settings,
    storyboards,
    tasks,
    workflows,
)

router = APIRouter()
router.include_router(health.router)
router.include_router(dramas.router)
router.include_router(episodes.router)
router.include_router(settings.router)
router.include_router(agent.router)
router.include_router(workflows.router)
router.include_router(tasks.router)
router.include_router(assets.router)
router.include_router(storyboards.router)
router.include_router(imports.router)
router.include_router(compose.router)
