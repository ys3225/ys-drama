# ai-drama 项目文件树

> 生成时间：2026-12-12　|　范围：仓库内除 `.git`、`node_modules`、`__pycache__` 外的全部文件
> 每个条目后的注释说明该文件/目录的职责。带 ★ 的是理解这个项目必须先看的文件。

---

## 一、完整目录树

```text
ys-drama/
├── README.md                                  ★ 项目说明：启动方式、部署约束、当前进度
├── PLAN.md                                    ★ 438 行完整方案：定位、选型、五层架构、实施路线
├── Makefile                                    统一命令入口：install / test / lint / check / backend / frontend / docker-*
├── docker-compose.yml                          单机全栈编排：backend + frontend(nginx) + 具名数据卷
├── .gitignore                                  忽略规则；重点是 .env、data/*、*.sqlite3 绝不入库
├── .gitattributes                              换行符与二进制文件属性约定
│
├── data/                                       运行时数据目录（本地开发）
│   └── .gitkeep                                占位文件，保证空目录能进 git
│
├── docs/                                       文档与汇报材料
│   ├── PROJECT_TREE.md                         本文件：文件树与职责说明
│   └── project-structure-summary.html          一页式结构摘要（A4 横向可打印）
│
├── backend/                                    Python 后端（独立 uv 工程，src 布局）
│   ├── pyproject.toml                          ★ 项目元数据 + 依赖 + Ruff / pytest 配置
│   ├── uv.lock                                 依赖锁定文件，保证可复现构建
│   ├── .env.example                            环境变量样例（不含真实 Key），复制为 .env 使用
│   ├── .dockerignore                           Docker 构建排除项
│   ├── Dockerfile                              后端镜像：python:3.11-slim + ffmpeg + Noto CJK 字体
│   │
│   ├── scripts/                                一次性运维脚本
│   │   ├── init_db.py                          初始化种子数据：厂商预设、风格预设、Agent 路径绑定
│   │   └── list_ark_models.py                  拉取火山方舟账号可见模型清单（只读、不产生费用）
│   │
│   ├── workspace/                              ★ 内容资产：Agent 运行时读取的提示词与技能
│   │   ├── prompts/                            4 份 system prompt（带 YAML frontmatter）
│   │   │   ├── script_rewriter.md              剧本改写：小说 → 短剧剧本
│   │   │   ├── extractor.md                    角色/场景/道具提取：含与已有资产智能去重
│   │   │   ├── prompt_generator.md             提示词工程师：图/视频提示词创作与保存
│   │   │   └── storyboard_breaker.md           分镜拆解：剧本 → 镜头表 + 视频提示词
│   │   └── skills/                             7 份技能文档（工具使用指南）
│   │       ├── script-rewriter/SKILL.md        剧本改写指南
│   │       ├── extractor/SKILL.md              角色、场景与道具提取指南
│   │       ├── storyboard-breaker/SKILL.md     分镜拆解指南
│   │       └── prompt-generator/               提示词生成的四类子技能
│   │           ├── character-prompt/SKILL.md   角色提示词：左侧正脸特写 + 右侧三视图
│   │           ├── scene-prompt/SKILL.md       场景提示词：广角建立镜头、无人物空镜
│   │           ├── prop-prompt/SKILL.md        道具提示词：白底单品、标准产品摄影
│   │           └── video-prompt/SKILL.md       视频提示词：分镜段落 → video_prompt
│   │
│   ├── src/app/                                应用源码根
│   │   ├── __init__.py                         包标识与 __version__
│   │   ├── main.py                             ★ FastAPI 入口：lifespan 建目录→建表→恢复任务→挂路由/静态
│   │   ├── config.py                           pydantic-settings 单例，集中读取全部环境变量
│   │   ├── dependencies.py                     FastAPI 公共依赖：DB session / 分页 / 当前用户
│   │   │
│   │   ├── core/                               基础设施层（不含业务）
│   │   │   ├── __init__.py                     包导出
│   │   │   ├── database.py                     SQLAlchemy 2.0 async + aiosqlite + WAL 模式
│   │   │   ├── paths.py                        统一路径解析：DATA_ROOT / STORAGE_ROOT / WORKSPACE_ROOT
│   │   │   ├── path_guard.py                   路径遍历防护：所有用户/数据库来源的相对路径必经校验
│   │   │   ├── security.py                     JWT、bcrypt 密码哈希、Fernet 加密 API Key
│   │   │   ├── response.py                     统一响应封装 {code, message, data}
│   │   │   ├── logging.py                      结构化日志 + URL 脱敏（避免 Key 写进日志）
│   │   │   ├── schema_patch.py                 轻量补列：SQLite 下 create_all 不会改已存在的表
│   │   │   └── ffmpeg.py                       ffmpeg 定位与调用：探测 / mock 素材 / 合成三处共用
│   │   │
│   │   ├── models/                             ORM 模型（共 21 张表）
│   │   │   ├── __init__.py                     集中导出，保证 init_db 时 Base.metadata 注册全部表
│   │   │   ├── base.py                         DeclarativeBase + 软删除 mixin + 时间戳 mixin
│   │   │   ├── drama.py                        dramas / episodes / episode_snapshots（剧集、分集、快照）
│   │   │   ├── asset.py                        characters / character_stylings / scenes / props /
│   │   │   │                                   storyboards + 3 张关联表（分集资产关联、分镜关联）
│   │   │   ├── task.py                         sys_task / video_merges / assets（任务、合成、素材库）
│   │   │   ├── config.py                       ai_service_configs / ai_service_providers /
│   │   │   │                                   style_presets / app_settings
│   │   │   └── agent.py                        agent_bindings：提示词与技能路径绑定
│   │   │
│   │   ├── schemas/                            Pydantic v2 出入参（API 契约层）
│   │   │   ├── __init__.py                     包导出
│   │   │   ├── common.py                       ORM 基类、分页参数、分页响应
│   │   │   ├── drama.py                        剧集 / 分集出入参
│   │   │   ├── asset.py                        角色 / 造型 / 场景 / 道具 / 分镜出入参
│   │   │   ├── task.py                         生成任务出入参
│   │   │   ├── config.py                       AI 配置 / 预设 / 应用设置 / Agent 绑定出入参
│   │   │   └── agent.py                        Agent 调用入参 + SSE 事件模型
│   │   │
│   │   ├── repositories/                       ★ 数据访问层，统一封装软删除过滤
│   │   │   ├── __init__.py                     包导出
│   │   │   ├── base.py                         BaseRepository[T]：默认排除 deleted_at
│   │   │   ├── drama.py                        剧集 / 分集仓储
│   │   │   ├── asset.py                        角色 / 造型 / 场景 / 道具 / 分镜仓储
│   │   │   ├── task.py                         任务与素材仓储
│   │   │   └── config.py                       配置、预设、Agent 绑定仓储
│   │   │
│   │   ├── services/                           业务服务层
│   │   │   ├── __init__.py                     包导出
│   │   │   ├── ai_config.py                    从配置表取启用的文本配置，解密 Key 供 LLM 使用
│   │   │   ├── llm_client.py                   LLM 客户端：方舟 OpenAI 兼容接口，httpx 直连 + function calling 循环
│   │   │   ├── task_queue.py                   生成任务队列：按 (类型, 厂商, 配置) 分通道 + 并发/RPM 限流
│   │   │   ├── task_runner.py                  任务执行器：状态机 + 提交 + 轮询 + 下载 + 落库
│   │   │   ├── media_download.py               媒体下载：只信任供应商 CDN、大小上限、原子落盘（SSRF 防护）
│   │   │   ├── media_probe.py                  媒体探测：宽高 / 时长 / 容器格式
│   │   │   ├── media_store.py                  媒体落盘：路径生成、URL 拼装、Asset 记录构造
│   │   │   └── compose.py                      成片合成：分镜拼接 + ASS 字幕烧录
│   │   │
│   │   ├── adapters/                           AI 厂商适配器（可插拔）
│   │   │   ├── __init__.py                     包导出
│   │   │   ├── base.py                         协议：生图 / 生视频的五方法契约
│   │   │   ├── registry.py                     注册表：按 provider 分派，新增厂商 = 1 文件 + 1 行注册
│   │   │   ├── ark_media.py                    火山方舟：生图直出 URL，生视频异步任务 + 轮询
│   │   │   └── mock_media.py                   本地 Mock：无外部依赖，产出可预览的占位素材
│   │   │
│   │   ├── agents/                             Agent 编排层
│   │   │   ├── __init__.py                     包导出
│   │   │   ├── graphs.py                       ★ LangGraph 编排：load_prompt → run_tools → END
│   │   │   ├── prompt_loader.py                从 agent_bindings 读路径，加载并拼装 system prompt
│   │   │   ├── tool_registry.py                Agent 工具注册表（工具名 → 实现）
│   │   │   └── tools/
│   │   │       ├── __init__.py                 包导出
│   │   │       └── agent_tools.py              剧本改写 / 资产提取 / 分镜拆解所需的全部工具实现
│   │   │
│   │   └── api/v1/                             HTTP 路由层（只做校验 + 调服务 + 返回）
│   │       ├── __init__.py                     包导出
│   │       ├── router.py                       ★ v1 路由汇总，新增接口在此 include 一次
│   │       ├── health.py                       健康检查 /health（Docker healthcheck 用）
│   │       ├── dramas.py                       剧集 CRUD
│   │       ├── episodes.py                     分集 CRUD
│   │       ├── settings.py                     AI 配置 / 厂商预设 / 风格预设 / 应用设置 / Agent 绑定
│   │       ├── agent.py                        Agent 调用：剧本改写、资产提取、分镜拆解（SSE 流式）
│   │       ├── tasks.py                        生成任务：创建生图/生视频、查进度、重试
│   │       ├── assets.py                       资产查询：按剧集列出角色 / 场景 / 道具
│   │       ├── storyboards.py                  分镜：查询、单条编辑、删除
│   │       └── compose.py                      成片合成：拼接已生成视频 + 字幕
│   │
│   └── tests/                                  后端测试（按层分目录，共 14 个测试文件）
│       ├── conftest.py                         共享 fixture：临时 SQLite + HTTP 客户端
│       ├── test_adapters/
│       │   ├── test_ark_media.py               方舟适配器契约测试：请求体形状 / 响应解析 / 错误映射
│       │   └── test_mock_media.py              Mock 适配器：确定性 + 无外部依赖
│       ├── test_agents/
│       │   ├── test_tool_registry.py           ★ 校验提示词引用的工具名与注册表完全一致
│       │   ├── test_agent_tools.py             工具落库测试（绕开 LLM，直测数据层）
│       │   └── test_storyboard_tools.py        分镜工具落库测试
│       ├── test_api/
│       │   ├── test_dramas.py                  健康检查 + 剧集/分集 CRUD 验收
│       │   ├── test_settings.py                密钥加密/脱敏、Agent 路径遍历防护
│       │   └── test_tasks.py                   任务 API：目标校验、防重复提交、重试约束
│       └── test_services/
│           ├── test_task_runner.py             执行器状态机 + 落盘 + 资产入库 + 实体回填
│           ├── test_task_recovery.py           断点恢复 + 通道限速 + 限流重试
│           ├── test_media_download.py          下载安全：SSRF 防护逐条锁死
│           ├── test_media_probe.py             媒体探测格式归一
│           ├── test_media_store.py             文件名约定、URL 拼装、图片头解析、校验和
│           └── test_compose.py                 字幕抽取/时间轴 + 真实 ffmpeg 拼接烧录
│
└── frontend/                                   Vue 3 前端（Vite）
    ├── package.json                            依赖与脚本：dev(3013) / build(vue-tsc + vite build) / preview
    ├── package-lock.json                       npm 锁定文件
    ├── index.html                              Vite 入口 HTML 模板
    ├── vite.config.ts                          Vite 配置：@ 别名、3013 端口、/api 与 /static 代理到 5679
    ├── tsconfig.json                           严格模式 TS 配置：noUnusedLocals、@/* 路径映射
    ├── .dockerignore                           Docker 构建排除项
    ├── Dockerfile                              两阶段：node:20 构建 → nginx:1.27 托管
    ├── docker/nginx.conf                       静态托管 + 反代；/api/v1/agent/ 单独关缓冲（SSE 必需）
    │
    └── src/
        ├── main.ts                             应用入口：装配 Pinia / Element Plus / Router / i18n
        ├── App.vue                             根组件：路由出口 + Element Plus 语言包切换
        ├── env.d.ts                            Vite 环境类型 + .vue 模块声明
        │
        ├── api/                                接口层（与后端路由一一对应）
        │   ├── request.ts                      ★ axios 实例：baseURL、拦截器、统一错误提示
        │   ├── dramas.ts                       剧集接口 + 类型定义
        │   ├── episodes.ts                     分集接口
        │   ├── assets.ts                       角色 / 场景 / 道具 / 分镜资产接口
        │   ├── storyboards.ts                  分镜查询、编辑、删除
        │   ├── tasks.ts                        生图 / 生视频任务创建与查询
        │   ├── agent.ts                        三个 Agent 的 SSE 调用封装
        │   └── settings.ts                     配置、预设、Agent 绑定接口
        │
        ├── components/studio/                  工作台的五个阶段面板
        │   ├── ScriptPanel.vue                 剧本改写：流式对话 + 结果采纳
        │   ├── AssetsPanel.vue                 资产生成：角色 / 场景 / 道具列表与生图
        │   ├── StoryboardPanel.vue             分镜表：拆解、逐条编辑、触发生视频
        │   ├── VideosPanel.vue                 视频制作：任务进度 + 成片预览
        │   └── ExportPanel.vue                 导出：合成、播放、下载成片
        │
        ├── composables/                        组合式函数
        │   ├── useSse.ts                       ★ SSE 解析：必须用 fetch + ReadableStream，EventSource 带不了鉴权头
        │   ├── useTaskPolling.ts               通用任务轮询 hook（默认 3s）
        │   └── useI18n.ts                      语言切换封装（界面语言 ≠ AI 生成语言）
        │
        ├── locales/                            多语言
        │   ├── index.ts                        createI18n 装配 + 语言校验 + 文档 lang 同步
        │   ├── zh.json                         中文词条
        │   └── en.json                         英文词条
        │
        ├── router/index.ts                     4 条路由：/ · /dramas/:id · /episodes/:id/studio · /settings
        │
        ├── stores/                             Pinia 状态
        │   ├── drama.ts                        剧集与分集列表、当前选中项
        │   ├── agent.ts                        Agent 运行态 + 三个 Agent 的调用封装
        │   ├── task.ts                         任务列表、轮询与状态归并
        │   └── settings.ts                     配置、预设、绑定
        │
        ├── styles/
        │   ├── main.css                        全局 CSS 变量与基础样式
        │   └── studio.css                      工作台四阶段布局
        │
        └── views/                              页面
            ├── Home.vue                        首页：剧集列表、新建 / 删除 / 进设置
            ├── DramaDetail.vue                 剧集详情：分集列表与增删
            ├── EpisodeStudio.vue               ★ 分集工作台：五个面板的容器与切换
            └── Settings.vue                    设置页：API Key、模型、Agent 绑定
```

---

## 二、按任务找文件

| 我想做的事 | 该改哪里 |
|---|---|
| 调提示词 / 改生成质量 | `backend/workspace/prompts/*.md` + 对应 `skills/*/SKILL.md`（改完跑 `test_tool_registry`） |
| 新增一个 AI 厂商 | `backend/src/app/adapters/` 加一个文件 + `registry.py` 注册一行 |
| 新增一个 API 接口 | `api/v1/` 加模块 → `router.py` include → `schemas/` 加入参出参 |
| 改数据库表结构 | `models/` 改 ORM + `core/schema_patch.py` 补列（SQLite 不会自动改表） |
| 改任务调度 / 并发 / 重试 | `services/task_queue.py`、`services/task_runner.py` + `.env` 里的并发与 RPM |
| 改成片分辨率 / 字幕样式 | `.env` 的 `COMPOSE_*`、`SUBTITLE_*`；逻辑在 `services/compose.py` |
| 改工作台交互 | `frontend/src/components/studio/*.vue` + 对应 `stores/` |
| 加一个页面 | `views/` 新建 + `router/index.ts` 注册 |
| 加文案 | `locales/zh.json` 与 `en.json` 同步加 key |
| 排查跨域 / 404 / SSE 卡顿 | `frontend/vite.config.ts`（开发）、`frontend/docker/nginx.conf`（生产） |

---

## 三、几个"不要随便动"的文件

| 文件 | 原因 |
|---|---|
| `workspace/prompts/*.md`、`skills/*/SKILL.md` | 已决定生成质量，属于内容资产；工具名还被测试强校验 |
| `agents/tool_registry.py` 与提示词里的工具名 | 两边必须完全一致，`test_tool_registry.py` 会拦 |
| `docker-compose.yml` 的 backend 副本数 | 队列是进程内 asyncio.Queue，多副本会各跑一套 |
| `backend/.env`、`data/*.sqlite3` | 含 Fernet 主密钥与加密后的 API Key，已在 `.gitignore` 中双重屏蔽 |
| `frontend/docker/nginx.conf` 的 `/api/v1/agent/` 段 | `proxy_buffering off` 是 SSE 逐字输出的前提 |
