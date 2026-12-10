# ai-drama · AI 短剧生成平台

Python + Vue 3 实现的 AI 短剧自动化生产平台：小说 → 剧本 → 资产 → 分镜 → 生视频 → 成片。

完整方案见 [PLAN.md](./PLAN.md)。

## 项目结构

```
ai-drama/
├── backend/            # FastAPI 后端（uv 工程，src 布局）
│   ├── src/app/        # api → services → repositories → models
│   ├── workspace/      # 11 份提示词/技能（Agent 从这里读，勿随意改）
│   └── Dockerfile
├── frontend/           # Vue 3 前端（Vite）
│   ├── src/            # views / components / stores / locales
│   ├── docker/nginx.conf
│   └── Dockerfile
├── data/               # SQLite 与生成素材（本地开发用）
├── docker-compose.yml  # 单机全栈部署
└── PLAN.md             # 完整方案与实施路线
```

## 后端快速开始

环境要求：Python 3.11+、uv。

```bash
cd backend
uv sync --all-extras        # 安装依赖（含 dev）
cp .env.example .env        # 配置环境变量（SECRET_KEY 务必替换）
uv run pytest               # 跑测试
uv run ruff check src tests # lint
uv run uvicorn app.main:app --reload   # 启动服务，默认 5679 端口
```

启动后验证：

```bash
curl http://localhost:5679/api/v1/health
```

## 前端快速开始

```bash
cd frontend
npm install
npm run dev                 # http://127.0.0.1:3013
```

开发期 Vite 把 `/api` 与 `/static` 代理到后端 `127.0.0.1:5679`，所以**后端要先启动**。
生产构建：`npm run build`（先跑 vue-tsc 类型检查，再出 `dist/`）。

## 部署（Docker Compose）

前置：Docker 20+、Docker Compose v2。

```bash
cp backend/.env.example backend/.env
# 把 SECRET_KEY 换成随机值：
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
docker compose up -d --build
```

访问 `http://<服务器>:8080`（前端 nginx，`/api` 已反代到后端）。
数据落在名为 `ai-drama-data` 的卷里（SQLite + 生成素材），重建容器不会丢。

几个必须知道的部署约束：

| 约束 | 原因 / 做法 |
|---|---|
| **后端只能单 worker、单副本** | 任务队列是进程内 `asyncio.Queue`；多 worker 会各跑一套队列，任务卡在没被消费的那份里。不要加 `--workers`，不要 `deploy.replicas` |
| **必须装 ffmpeg + 中文字体** | 成片拼接与 ASS 字幕烧录依赖 ffmpeg/libass；镜像已装 `ffmpeg` 与 `fonts-noto-cjk`，并把 `SUBTITLE_FONT` 设为 `Noto Sans CJK SC`。若沿用微软雅黑，容器里找不到字形会渲染成方框 |
| **SSE 要关 nginx 缓冲** | Agent 是流式输出，`proxy_buffering on` 会让 token 攒成一坨才吐；`docker/nginx.conf` 里 `/api/v1/agent/` 已单独 `proxy_buffering off` |
| **参考图要给公网地址** | 视频模型引用本地参考图时，供应商要能访问到图；设置 `PUBLIC_BASE_URL` 指向可公网访问的域名 |
| **限额别拉满** | 厂商多按 RPM 限流，只调并发没用；必要时设 `IMAGE_CHANNEL_RPM` / `VIDEO_CHANNEL_RPM`（次/分钟） |

只在本机跑（不走 Docker）也可以，见上面两节的快速开始；此时 `SUBTITLE_FONT` 保持默认的微软雅黑即可。

## 发布前检查

```bash
make check      # ruff check + pytest + vue-tsc + vite build
```

## 当前进度

- [x] 阶段 0：标准工程骨架 + 19 工具注册表测试
- [x] 阶段 1：FastAPI 入口、配置/安全/路径防护、21 张表、仓储层、剧集与分集 CRUD
- [x] 阶段 2：设置页（API Key 加密入库、Agent 绑定可编辑）
- [x] 阶段 3：剧本改写 + 资产提取 Agent（SSE 流式 + 工具落库）
- [x] 阶段 4：生成链路（适配器层、分通道队列、轮询阶梯、安全下载、落盘入资产）
- [x] 阶段 5：分镜拆解 + 成片合成（分镜 REST、逐镜生视频、ffmpeg 拼接与字幕烧录）
- [x] 阶段 6：打磨（断点恢复细化、通道限速、429 退避、界面中英双语、Docker 部署）
- [x] 真实文生图接入：`doubao-seedream-4-0-20260415`（方舟 `images/generations`），
      支持文生图与参考图生图；人像默认竖版 `1728x2304`、道具 `2048x2048`、场景 `2K`
- [x] 真实生视频接入：请求契约与配置已就位（设置页 video 配置 id=5，
      `doubao-seedance-1-0-pro-fast-251015`，Key 复用文本模型）
- [ ] 生视频可用性：**卡在账号开通**，不是代码 —— 实测该账号下
      `doubao-seedance-1-0-pro-fast-251015` 返回 `InvalidEndpointOrModel.NotFound`（该型号已下线），
      清单里其余 5 个视频模型（seedance 2.0 / 2.0-fast / 2.0-mini / 2.5 / 2.5-flash）
      全部 `ModelNotOpen`（未开通）。在方舟控制台「模型开通」开通任一视频模型后，
      把设置页 video 配置的模型 ID 改成它即可，无需改代码
- [ ] 待补：配音、BGM、转场（阶段 6 之后的增强项）

### 生视频参数怎么写（很重要）

方舟视频模型的参数位置随代际不同，写错不会报错，只会被当成提示词静默忽略：

| 模型代际 | 参数位置 | 例子 |
|---|---|---|
| Seedance 1.x | 写进 `content[].text` 末尾 | `... --resolution 1080p --duration 5 --watermark false` |
| Seedance 2.x | 请求体顶层字段 | `{"duration": 5, "resolution": "720p", "ratio": "16:9"}` |

适配器按模型名自动判断（`doubao-seedance-1-*` → text 开关，其余 → body 字段）。
换成自定义接入点（`ep-...`）或判断不准时，在设置页「额外参数」里显式指定：
`{"param_style": "text"}` 或 `{"param_style": "body"}`。

带首帧（图生视频）时 `ratio` 会被强制为 `adaptive`——这是 2.x 文档的硬约束，
传 16:9 会被 `InvalidParameter.TaskTypeConstraint` 拒掉。

## 开发规范

- **类型注解**：所有函数签名必须带类型注解与 docstring（Args/Returns/Raises）
- **分层**：`api → services → repositories → models`，路由层不写业务逻辑
- **工具名**：Agent 工具名以 `workspace/` 提示词为准，由 `tests/test_agents/test_tool_registry.py` 强制校验
- **代码风格**：Ruff（line-length 100），提交前跑 `ruff check` 与 `ruff format`
