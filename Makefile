.PHONY: help install test lint format typecheck build check backend frontend docker-build docker-up docker-down docker-logs

help:
	@echo "可用命令:"
	@echo "  install       安装后端依赖（含 dev）"
	@echo "  test          后端 pytest"
	@echo "  lint          ruff check"
	@echo "  format        ruff format"
	@echo "  typecheck     前端 vue-tsc 类型检查"
	@echo "  build         前端生产构建"
	@echo "  check         发布前全量校验：lint + test + typecheck + build"
	@echo "  backend       本地起后端（热重载，5679）"
	@echo "  frontend      本地起前端（3013）"
	@echo "  docker-build  构建前后端镜像"
	@echo "  docker-up     docker compose 起全栈（8080）"
	@echo "  docker-down   停掉全栈（保留数据卷）"
	@echo "  docker-logs   跟踪后端日志"

install:
	cd backend && uv sync --all-extras
	cd frontend && npm ci

test:
	cd backend && uv run pytest

lint:
	cd backend && uv run ruff check src tests

format:
	cd backend && uv run ruff format src tests

typecheck:
	cd frontend && npx vue-tsc --noEmit

build:
	cd frontend && npm run build

# 发布前跑这个：后端静态检查 + 测试，前端类型检查 + 构建
check: lint test typecheck build

backend:
	cd backend && uv run uvicorn app.main:app --reload --port 5679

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
