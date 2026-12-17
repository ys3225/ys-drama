.PHONY: help install test lint format typecheck build check smoke backend frontend docker-build docker-up docker-down docker-logs

help:
	@echo "可用命令:"
	@echo "  install       安装前后端依赖（含 dev）"
	@echo "  test          后端 pytest + 前端 Node 测试"
	@echo "  lint          ruff check"
	@echo "  format        ruff format"
	@echo "  typecheck     前端 vue-tsc 类型检查"
	@echo "  build         前端生产构建"
	@echo "  check         静态检查、前后端测试、类型检查与构建"
	@echo "  smoke         Docker 隔离环境验证登录、生成、导出与恢复"
	@echo "  backend       本地起后端（热重载，5679）"
	@echo "  frontend      本地起前端（3013）"
	@echo "  docker-build  构建前后端镜像"
	@echo "  docker-up     docker compose 起全栈（8080）"
	@echo "  docker-down   停掉全栈（保留数据卷）"
	@echo "  docker-logs   跟踪后端日志"

install:
	cd backend && uv sync --frozen --all-extras
	cd frontend && npm ci

test:
	cd backend && uv run --frozen --all-extras python -m pytest
	cd frontend && npm test

lint:
	cd backend && uv run --frozen --all-extras ruff check src tests scripts/init_db.py scripts/smoke_compose.py

format:
	cd backend && uv run --frozen --all-extras ruff format src tests scripts/init_db.py scripts/smoke_compose.py

typecheck:
	cd frontend && npx vue-tsc --noEmit

build:
	cd frontend && npm run build

# npm run build 已包含 vue-tsc 类型检查
check: lint test build

smoke:
	cd backend && uv run --frozen --all-extras python scripts/smoke_compose.py

backend:
	cd backend && uv run --frozen --all-extras uvicorn app.main:app --host 127.0.0.1 --reload --port 5679

frontend:
	cd frontend && npm run dev

docker-build:
	docker compose build

docker-up:
	docker compose up -d

docker-down:
	docker compose down

docker-logs:
	docker compose logs -f backend
