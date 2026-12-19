# ys-drama · AI 短剧生成平台

**把一篇小说，变成一部完整的短剧成片。** ys-drama 是一个开源的 AI 短剧自动化生产平台，后端基于 FastAPI + LangGraph，前端基于 Vue 3 + Vite，把「剧本改写 → 资产制作 → 分镜拆解 → 视频生成 → 合成导出」整条产线放进同一个工作室。

- **四个专职 Agent**：剧本改写、资产提取、分镜拆解、提示词生成，各自拥有独立子图、工具白名单与规则校验，支持主备模型切换与流式进度。
- **三道人工闸门**：剧本定稿、资产确认、分镜定稿。LangGraph `interrupt` 暂停等待审批，支持带修改意见打回重做、失败阶段重试；SQLite checkpointer 让刷新页面或重启服务后仍可继续审批。
- **多模型可插拔**：文本、图像、视频、配音分别配置供应商与模型，支持火山方舟、智谱等；也提供本地 mock 视频，不调外部服务就能跑通全流程。
- **竖屏短剧链路**：角色/场景基准图融合首帧、配音与字幕时间轴对齐、FFmpeg 带转场合成；未通过校验的镜头只生成预览，不覆盖正式成片。
- **工程化交付**：任务队列与断点续跑、Docker Compose 单机部署、离线测试与冒烟脚本。

完整方案与实施路线见 [PLAN.md](./PLAN.md)。

## 界面预览

![分镜定稿人工审批闸门](docs/screenshots/workflow-gate.png)

| 剧集库 | 剧本改写 |
| --- | --- |
| ![剧集库](docs/screenshots/home.png) | ![剧本改写](docs/screenshots/studio-script.png) |

| 资产制作 | 分镜拆解 |
| --- | --- |
| ![资产制作](docs/screenshots/studio-assets.png) | ![分镜拆解](docs/screenshots/studio-storyboard.png) |

## 获取代码

```powershell
git clone https://github.com/ys3225/ys-drama.git
Set-Location ys-drama
```

## 项目结构

```
ys-drama/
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

## 本机快速开始

下列命令在 Windows PowerShell 中运行。准备 Python 3.11 或更高版本、uv、Node.js 22 和 npm。用本机 FFmpeg 合成时，确保 `ffmpeg`、`ffprobe` 在 PATH 中，FFmpeg 支持 libass，系统已安装 `SUBTITLE_FONT` 指定的中文字体。

### 启动后端

在仓库根目录执行。已有 `backend/.env` 时保留原配置。测试已有项目的副本时，把 `SQLITE_PATH` 和 `STORAGE_PATH` 都改到独立目录。

```powershell
Set-Location backend
uv sync --frozen --all-extras
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv run --frozen --all-extras uvicorn app.main:app --host 127.0.0.1 --port 5679 --reload
```

首次启动会建表并补齐厂商预设、风格、Agent 绑定。开发模式留空 `STUDIO_PASSWORD` 时免登录，仅限本机使用。保存真实 API Key 前先设置并妥善保管独立的随机 `SECRET_KEY`。

### 启动前端

另开一个 PowerShell，从仓库根目录检查后端并启动前端。

```powershell
Invoke-RestMethod http://127.0.0.1:5679/api/v1/health
Set-Location frontend
npm.cmd ci
npm.cmd run dev
```

打开 [工作室](http://127.0.0.1:3013)。Vite 将 `/api` 和 `/static` 代理到本机后端。`npm.cmd run build` 会先做类型检查，再构建到 `frontend/dist/`。

## 本机合并启动

完成前端构建并关闭旧的 5679 后端后，可以在仓库根目录运行 `backend\.venv\Scripts\python.exe -X utf8 backend\scripts\local_studio.py`。打开 [本机工作室](http://127.0.0.1:5679/) 即可。开发时仍可按上文分开启动前后端。

## 分镜连续性和发布检查

[《匠心》逐镜审片与补拍清单](docs/匠心-审片与补拍清单.md)列出了新版工作台的操作和验收方法。

后端启动时自动补充可空的分镜场号列。剧本使用 `## S01 | 地点 | 时间` 等场号时，旧分镜需先在编辑窗逐镜填写场号，才能重新正式导出。未核对场次、漏场、乱序、重复视频和待重制镜头只生成预览。旧成片保留。没有场号的自由文本仍可合成，剧情完整性需要人工确认。

## 免费跑通视频和导出

1. 创建短剧和分集，进入「分镜拆解」，在「本集模型」里确认视频为「本地测试视频（免费）」`mock / mock-video`。
2. 手动添加分镜，填写画面描述和台词，逐镜点击「生视频」。这条路径可以跳过 AI 改写、资产提取和生图。真实文本、图片模型仍可能收费。
3. 等待视频回填，进入「合成导出」生成预览。刷新后可以从历史记录重新打开。含测试片段或缺镜的合成只作预览，保留已有正式成片。

本地模型通过 FFmpeg 生成 2 至 5 秒的纯色片段，无需 API Key，不调用外部视频服务。仅当库中没有视频配置时，启动才会创建免费默认项。旧库若没有这一项，在设置中新增 `video` 类型，厂商选 `mock`，模型填 `mock-video`，地址使用 `https://mock.invalid`，再为测试分集明确选用它。**已有视频配置可能收费，请先核对本集选择。**

## 单机部署（Docker Compose）

适用于共享同一权限的受信任工作室。需要 Docker、Compose v2.24 或更高版本及独立的 HTTPS 反向代理。升级已有环境前先停写，按[备份与恢复](./docs/BACKUP.md)保存数据库、素材和对应版本，另行保管环境配置与原始密钥。

1. 在仓库根目录准备 `backend/.env`。仅在文件不存在时从 `backend/.env.example` 复制。
2. 新部署设置两个独立随机值，`SECRET_KEY` 至少 32 字符，`STUDIO_PASSWORD` 至少 16 字符。可分别运行 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成。已有密文依赖原密钥，禁止直接覆盖。旧密钥不符合要求时先在隔离副本验证迁移或重新录入流程。
3. 保持 `TASK_QUEUE_ENABLED=true`。Compose 强制使用生产模式、容器数据路径和 `Noto Sans CJK SC` 字体，镜像已包含 FFmpeg 和中文字体。
4. 在同一主机上通过 HTTPS 网关将站点整体代理到 `127.0.0.1:8080`。生产会话使用 Secure Cookie。保留视频 Range 请求，为 `/api/v1/agent/` 关闭响应缓冲并设置足够长的读取超时。保持后端 `127.0.0.1:5679` 仅本机可达。

```powershell
docker compose config --quiet
docker compose up -d --build
docker compose ps
Invoke-RestMethod http://127.0.0.1:5679/api/v1/health
```

用配置好的 HTTPS 域名登录工作室。SQLite 和素材保存在 Compose 的 `ai-drama-data` 命名卷。队列与会话保存在进程内，**后端只能运行一个 worker、一个副本**。重启后需重新登录。正式录入前检查[上线清单](./docs/PRODUCTION_READINESS.md)。

## 发布前验证

安装上述依赖后，在仓库根目录执行。装有 GNU Make 的环境也可以使用 `make check` 和 `make smoke`。

```powershell
Set-Location backend
uv run --frozen --all-extras ruff check src tests scripts/init_db.py scripts/smoke_compose.py
uv run --frozen --all-extras python -m pytest -q
Set-Location ../frontend
npm.cmd test
npm.cmd run build
Set-Location ../backend
uv run --frozen --all-extras python scripts/smoke_compose.py
```

最后一步需要 Docker。脚本会创建独立 Compose 项目和临时数据卷，验证 HTTPS 登录、免费生成、重复导出、备份恢复，最后清理测试环境。

## 后续切换真实视频

保留免费配置，新增方舟 `ark` 视频配置，**创建时取消「默认」**，只在一个测试分集选择。使用账号已开通的模型或接入点。当前适配器接受 4 至 12 秒的镜头，本地参考图通过 data URL 传递，无需公开素材目录。先落实[付费试跑与发布验收](./docs/PRODUCTION_READINESS.md)，再扩大使用范围。接入其他协议需要实现并注册 `MediaAdapter`。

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

## Agent 架构与人工闸门工作流

- 四个 Agent 规格集中在 `backend/src/app/agents/specs.py`：`script_rewriter` / `extractor` / `storyboard_breaker` / `prompt_generator`，各自拥有独立的工具白名单与校验器。`graphs.py` 为每个 Agent 编译 `load_prompt → run_tools → validate → END`；LangGraph state 只保留可序列化字段，数据库会话/模型配置/SSE 回调通过运行时闭包注入。
- `prompt_generator` 已接入 `POST /api/v1/agent/generate-prompts`（`episode_id`、可选 `instruction` / `config_id` / `content_lang`）。保存角色、造型卡、场景、道具的最终提示词时，工具会自动把剧集所选视觉风格注入最前方。
- 一集的人工闸门工作流（LangGraph `interrupt` + SQLite checkpointer）：
  - `POST /api/v1/workflows/episodes/{episode_id}/start` 启动，自动跑完当前阶段并停在审批节点；
  - `POST /api/v1/workflows/episodes/{episode_id}/resume`，`{"action": "approve" | "reject", "feedback": "..."}`：`approve` 推进下一阶段，`reject` 附带修改意见退回同一阶段重做（同一阶段最多连续退回 3 次）；
  - `POST /api/v1/workflows/episodes/{episode_id}/retry` 重试失败的阶段（仅当检查点存在失败任务时可用）；
  - `GET /api/v1/workflows/episodes/{episode_id}` 查看当前状态与待审批载荷；阶段执行失败时返回 `status: "failed"`、失败阶段 `stage` 与 `error`，不会误报完成。
  - 闸门依次为：剧本定稿 → 资产确认 → 分镜定稿。生视频与合成导出仍由 `sys_task` 任务队列负责，不在工作流图内执行；任一阶段模型报错或校验失败都在当前阶段被拦截，不会推进到下一闸门或完成态。
- 前端工作台已接入闸门 UI：分集顶部「AI 工作流」条可启动/重跑并显示待审批阶段，审批弹窗展示剧本预览、资产清单、分镜表与规则警告；`approve` 自动进入下一阶段并切换对应面板，`reject` 必须填写修改意见后重做当前阶段；刷新页面仍停在闸门时会自动恢复审批卡片；阶段失败时流程条显示失败阶段与原因，并提供「重试该阶段」。
- checkpoint 默认写入 `../data/workflow-checkpoints.sqlite3`，可用 `CHECKPOINT_PATH` 覆盖；服务重启后可继续审批。

## 开发规范

- **类型注解**：所有函数签名必须带类型注解与 docstring（Args/Returns/Raises）
- **分层**：`api → services → repositories → models`，路由层不写业务逻辑
- **工具名**：Agent 工具名以 `workspace/` 提示词为准，由 `tests/test_agents/test_tool_registry.py` 强制校验
- **代码风格**：Ruff（line-length 100），提交前跑 `ruff check` 与 `ruff format`

## 开源协议

本项目采用 [MIT License](./LICENSE) 开源。前端界面使用的 [Lucide](https://lucide.dev/) 图标遵循其自身的 [ISC 许可证](./docs/frontend-review/Lucide-LICENSE.txt)。
