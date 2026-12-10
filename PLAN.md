# AI 短剧生成平台（ai-drama）完整方案

> Python + Vue 3 技术栈 · 参考 `huobao-drama`（全 TypeScript）进行跨语言重构
> 制定日期：2026-12-10 · 最近修订：2026-12-10（工程规范化 + P0 修正）

---

## 一、项目定位与思路

目标是用 **Python + Vue 3** 搭建一套 AI 短剧自动化生产平台，实现从小说到成片的全流程：小说 → 剧本改写 → 资产提取 → 生图 → 分镜拆解 → 生视频 → 字幕拼接导出。

关键判断：参考项目 `huobao-drama` 已经是产品级实现，最值钱的部分（提示词、Agent 工作流、数据模型、适配器抽象）都已沉淀成文件。因此**不做从零设计，而是 1:1 迁移 + 换栈**：

- 提示词 / 技能：原样复制（已决定生成质量，不可重写）
- 数据模型：20 张表字段照搬，仅 TS → Python 翻译
- 业务逻辑：适配器、任务队列、生成生命周期按原设计重写
- 前端：用 Vue 3 + Vite 替换 Nuxt 3，复刻工作台交互

---

## 二、技术选型（已确认）

| 层 | 选型 | 说明 |
|---|---|---|
| 后端框架 | Python 3.11+ + FastAPI + Uvicorn | 原生 async，SSE 流式天然适配 AI |
| 数据库 | SQLite + SQLAlchemy 2.0 + aiosqlite | 开发零安装，WAL 模式 |
| Agent 编排 | LangGraph + langchain-openai | 兼容 OpenAI 格式中转站 |
| 任务队列 | asyncio.Queue + 通道限流 | 配合 sys_task 表做断点恢复 |
| 前端 | Vue 3 + Vite + Pinia + Vue Router + Element Plus + vue-i18n | 去掉 Nuxt 的 SSR 负担 |
| 媒体处理 | FFmpeg（系统或 imageio-ffmpeg） | 拼接、字幕、海报帧 |
| 包管理 | **uv + pyproject.toml** | 依赖锁定、虚拟环境，优于 requirements.txt |
| 代码质量 | **Ruff（lint + format）+ pytest** | 统一风格，类型注解齐全，便于排查 |

依赖声明写在 `pyproject.toml`，用 `uv sync` 安装。

---

## 三、系统架构（五层）

```
前端 Vue 3          → 页面 / Pinia / SSE 订阅（fetch 流式，非 EventSource）
API 网关 FastAPI    → REST + SSE + Pydantic 校验 + JWT
业务服务层          → Agent 编排 / 任务队列 / 模型适配器 / FFmpeg 合成
数据层              → SQLite + 文件存储
外部 AI 服务        → LLM / 生图 API / 生视频 API
```

## 四、核心生产流水线（八步）

1. 小说 / 创意输入
2. 剧本改写（Agent `script_rewriter`）
3. 资产提取：角色 / 场景 / 道具去重（Agent `extractor`）
4. 提示词生成：图 / 视频提示词（Agent `prompt_generator`）
5. 角色 / 场景 / 道具生图（适配器 · 文生图）
6. 分镜拆解：镜头 / 时长 / 视频提示词（Agent `storyboard_breaker`）
7. 分镜生视频（适配器 · 图生/文生视频 + 异步轮询）
8. 字幕 / 配音 / FFmpeg 拼接导出成片

四个阶段工作台（前端视角）：**剧本 → 资产制作 → 视频制作 → 导出**。

---

## 五、完整目录结构（标准 Python 工程布局）

采用 PEP 621 `src` 布局，便于隔离源码、避免测试时误导入、支持多包共存：

```text
ai-drama/
├── PLAN.md                               # 本方案文档
├── README.md                             # 项目说明与快速启动
├── Makefile                              # 常用命令封装（dev/test/lint/migrate）
│
├── backend/                              # Python 后端（独立 uv 工程）
│   ├── pyproject.toml                    # ★项目元数据 + 依赖 + Ruff/pytest 配置
│   ├── uv.lock                           # uv 锁定文件（提交入库，保证可复现）
│   ├── .env.example                      # 环境变量样例（不含真实 Key）
│   ├── Dockerfile                        # 后端镜像
│   ├── src/
│   │   └── app/                          # src 布局：源码根，可编辑安装
│   │       ├── __init__.py               # 包标识 + __version__
│   │       ├── main.py                   # FastAPI 入口 + lifespan
│   │       ├── config.py                 # pydantic-settings 单例
│   │       ├── dependencies.py           # FastAPI 公共依赖（get_db / current_user）
│   │       │
│   │       ├── core/                     # 基础设施（无业务）
│   │       │   ├── __init__.py
│   │       │   ├── database.py           # engine/AsyncSession/Base/init_db
│   │       │   ├── paths.py              # DATA_ROOT/STORAGE_ROOT/WORKSPACE_ROOT 解析
│   │       │   ├── response.py           # 统一响应 ok()/fail()、now()
│   │       │   ├── security.py           # JWT + API Key 加解密（Fernet）
│   │       │   ├── logging.py            # 日志、任务日志（URL 脱敏）
│   │       │   └── path_guard.py         # ★路径遍历防护：resolve 后校验前缀
│   │       │
│   │       ├── models/                   # SQLAlchemy ORM（21 张表）
│   │       │   ├── __init__.py
│   │       │   ├── base.py               # DeclarativeBase + 软删除 mixin + 时间戳 mixin
│   │       │   ├── drama.py              # Drama / Episode / EpisodeSnapshot
│   │       │   ├── asset.py              # Character/Styling/Scene/Prop/Storyboard + 关联表
│   │       │   ├── task.py               # SysTask / VideoMerge / Asset
│   │       │   ├── config.py             # AIServiceConfig/Provider/StylePreset/AppSetting
│   │       │   └── agent.py              # AgentBinding（提示词/技能路径绑定）
│   │       │
│   │       ├── repositories/             # ★数据访问层：统一封装软删除过滤
│   │       │   ├── __init__.py
│   │       │   ├── base.py               # BaseRepository[T]：默认排除 deleted_at
│   │       │   └── ...                   # 按域一个文件
│   │       │
│   │       ├── schemas/                  # Pydantic v2 出入参
│   │       │   ├── __init__.py
│   │       │   ├── common.py drama.py asset.py task.py agent.py
│   │       │
│   │       ├── api/
│   │       │   ├── __init__.py
│   │       │   ├── deps.py               # 组合 dependencies
│   │       │   └── v1/                   # 版本化路由
│   │       │       ├── __init__.py router.py
│   │       │       ├── dramas.py episodes.py characters.py scenes.py props.py storyboards.py
│   │       │       ├── tasks.py agent.py merge.py settings.py upload.py auth.py health.py
│   │       │
│   │       ├── adapters/                 # AI 厂商适配器
│   │       │   ├── __init__.py
│   │       │   ├── base.py               # Adapter Protocol(5 方法) + 数据类
│   │       │   ├── registry.py           # 注册表 + 工厂函数
│   │       │   ├── openai_image.py gemini_image.py volcengine_image.py
│   │       │   └── volcengine_video.py minimax_video.py wan_video.py
│   │       │
│   │       ├── services/                 # 业务逻辑层
│   │       │   ├── __init__.py
│   │       │   ├── ai_config.py          # 取启用配置、失效回退
│   │       │   ├── generation.py         # ★生成生命周期 + resume_interrupted_tasks()
│   │       │   ├── task_queue.py         # asyncio.Queue 通道 + 限流 + 防重复
│   │       │   ├── storage.py            # 下载/base64 存图/缩略图/海报帧/GC
│   │       │   ├── ffmpeg_merge.py       # 拼接、烧字幕、提帧、剪映工程 JSON
│   │       │   └── prompt_service.py     # 风格预设 + @名字 引用解析
│   │       │
│   │       └── agents/                   # LangGraph 4 个 Agent
│   │           ├── __init__.py
│   │           ├── state.py              # TypedDict 状态定义
│   │           ├── registry.py           # Agent 名 → graph 映射
│   │           ├── prompt_loader.py      # 按路径加载提示词 + 语言变体回退
│   │           ├── skill_loader.py       # 递归扫描技能目录 + 语言回退
│   │           ├── defaults.py           # 代码内置兜底提示词
│   │           ├── tool_registry.py       # ★19 个工具的唯一注册处
│   │           ├── script_rewriter.py extractor.py storyboard_breaker.py prompt_generator.py
│   │           └── tools/                # @tool 实现，内部调 repository
│   │               └── __init__.py
│   │
│   ├── workspace/                        # ★已迁移的提示词与技能（见第七节）
│   │   ├── prompts/                      # 4 份主指令
│   │   └── skills/                       # 7 份方法论
│   │
│   ├── scripts/
│   │   ├── init_db.py                    # 建表 + 风格预设种子
│   │   └── import_from_huobao.py         # 存量数据迁移（可选）
│   │
│   └── tests/                            # pytest
│       ├── conftest.py                   # 共享 fixtures（async client / db / tmp workspace）
│       ├── test_agents/test_tool_registry.py  # ★断言 19 工具名与提示词一致
│       ├── test_adapters/                # 适配器 mock 测试
│       └── test_services/                # 任务状态机测试
│
└── frontend/
    ├── package.json vite.config.ts tsconfig.json index.html
    └── src/
        ├── main.ts App.vue
        ├── router/index.ts
        ├── stores/                       # drama / agent / task / settings
        ├── api/                          # request.ts + 按域封装
        ├── composables/                  # useSse / useTaskPolling / useI18n
        ├── views/                        # Home / DramaDetail / EpisodeStudio / Settings
        ├── components/                   # studio/四面板 + TaskDrawer + AssetCard + PromptEditor + ModelSelect
        ├── locales/                      # zh.json / en.json
        └── styles/                       # main.css / studio.css
```

---

## 六、数据库设计

照搬原项目 20 张表，另加 1 张 `agent_bindings`：

| 域 | 表 |
|---|---|
| 内容域 | `dramas` `episodes` `characters` `character_stylings` `scenes` `props` `storyboards` `episode_characters` `episode_scenes` `episode_props` `storyboard_characters` `storyboard_props` `episode_snapshots` |
| 配置域 | `ai_service_configs` `ai_service_providers` `style_presets` `app_settings` |
| 任务资产域 | `sys_task` `video_merges` `assets` |
| 新增 | `agent_bindings` |

要点：
- 时间戳统一用 String 存 ISO 字符串，布尔用 SQLAlchemy `Boolean`（SQLite 自动存 0/1）
- `sys_task` 是图片/视频共用的统一任务表，`params` 用 `JSON` 类型列
- `agent_bindings` 字段：`agent_type`(PK) / `prompt_path` / `skill_paths`(JSON) / `updated_at`
- `deleted_at` 软删除：由 `models/base.py` 的 mixin + `repositories/base.py` 统一过滤，禁止在各处手写

---

## 七、提示词与技能体系（已完成迁移）

采用**两个平级独立目录 + 路径绑定**的设计：

- `workspace/prompts/`：4 份主指令，管"Agent 该干什么、调什么工具"
- `workspace/skills/`：7 份方法论，管"具体怎么写好"
- 两者零耦合，关联关系存 `agent_bindings` 表，设置页可视化编辑

已迁移的 11 个中文基础文件（原项目零改动，逐份校验一致）：

```text
prompts/
  script_rewriter.md       19 行  小说→剧本，场景头/对白格式
  extractor.md             36 行  资产提取，去重规则+道具判定三问
  storyboard_breaker.md    50 行  分镜拆解，时长公式+3秒分段
  prompt_generator.md      34 行  图/视频提示词，场景图无人物
skills/
  script-rewriter/SKILL.md        56 行  改写五原则+格式示例
  extractor/SKILL.md              68 行  字段级规范+造型卡规则
  storyboard-breaker/SKILL.md     84 行  节拍识别+节奏分层时长表
  prompt-generator/
    character-prompt/SKILL.md     57 行  正脸特写+三视图
    scene-prompt/SKILL.md         61 行  广角建立镜头·无人物
    prop-prompt/SKILL.md          43 行  白底单品产品摄影
    video-prompt/SKILL.md         71 行  信息头+3秒分段
```

技能目录分层原因：第一层目录名 = Agent 归属（加载器按前缀匹配），第二层解决 `prompt_generator` 四种互相冲突的规范各自独立维护。`skill_loader.py` 必须**按前缀递归扫描**。

加载流程（含路径安全校验）：

```
请求(agent_type + content_lang)
  → 查 agent_bindings 取 prompt_path / skill_paths
  → path_guard 校验：resolve 后必须在 WORKSPACE_ROOT 内  ★防路径遍历
  → 推导语言变体（<name>.en.md / SKILL.en.md），缺失回退基础版
  → 拼 system prompt：主 prompt + 技能全文 + 声音指令 + 语言指令
```

语言变体（en/ja/ko）暂未迁移，后续按同名加后缀补入即可。

---

## 八、工具注册表（★19 个，名字必须与提示词逐字一致）

从 11 份提示词/技能中精确提取，Python 侧必须用**完全相同的名字**注册 `@tool`，否则 Agent 调用时报"工具不存在"。按归属分组：

| Agent | 工具名 | 用途 |
|---|---|---|
| script_rewriter | `read_episode_script` | 读取原始小说内容 |
| script_rewriter | `save_script` | 保存改写后的剧本 |
| extractor | `read_script_for_extraction` | 读取格式化剧本 |
| extractor | `read_existing_characters` | 读已有角色 + 当前集关联 |
| extractor | `read_existing_scenes` | 读已有场景 + 当前集关联 |
| extractor | `read_existing_props` | 读已有道具 + 当前集关联 |
| extractor | `save_dedup_characters` | 去重合并保存角色 |
| extractor | `save_dedup_scenes` | 去重合并保存场景 |
| extractor | `save_dedup_props` | 去重合并保存道具 |
| storyboard_breaker | `read_storyboard_context` | 读剧本/角色/场景/道具/已有分镜 |
| storyboard_breaker | `save_storyboards` | 批量保存分镜（含 replace_existing） |
| storyboard_breaker / prompt_generator | `update_storyboard` | 更新分镜（仅指定字段） |
| prompt_generator | `read_characters` | 读角色（含造型卡） |
| prompt_generator | `read_scenes` | 读场景 |
| prompt_generator | `read_props` | 读道具 |
| prompt_generator | `save_character_final_prompt` | 保存角色默认造型提示词 |
| prompt_generator | `save_character_styling_final_prompt` | 保存角色特定造型卡提示词 |
| prompt_generator | `save_scene_final_prompt` | 保存场景提示词 |
| prompt_generator | `save_prop_final_prompt` | 保存道具提示词 |

**强制校验**：`tests/test_agents/test_tool_registry.py` 扫描 workspace 下所有 md，提取 `read_*/save_*/update_*` 名字，断言全部存在于 `TOOL_REGISTRY`。改名提示词或工具时测试会立刻失败。

⚠️ 注意：早期草拟的方案里写过 `read_script` 这个名字，**提示词里不存在**，切勿注册它——正确名字是 `read_episode_script` 和 `read_script_for_extraction`。

---

## 九、后端关键设计

### 1. Agent 层（LangGraph）
- 4 个 Agent 各建一个 `StateGraph`，状态用 `TypedDict`，工具用 `@tool`
- system prompt 由 `buildInstructions()` 动态拼装（见第七节）
- **已知限制**：用 `sys_task` 自研恢复，LangGraph 不做 checkpointer 状态持久化；SSE 断线后无法续传之前的流式内容
- 前端通过 SSE 订阅节点进度（用 fetch 流式，见第十节）

### 2. 适配器层
用 Python `Protocol` 复刻原 5 个方法：`build_generate_request` / `parse_generate_response` / `build_poll_request` / `parse_poll_response` / `extract_url`。注册表按 provider 分派，新增厂商只加一个文件。

### 3. 任务层（关键难点）
- 状态机：`processing → submitting → completed/failed`
- 按 `(type, provider, config_id)` 建独立队列通道做并发限流
- 视频轮询阶梯间隔：前 6 次 5s → 10s → 3 分钟后 15s
- 启动时 `resume_interrupted_tasks()` 扫未完成任务重新入队（防断电丢单）
- 防重复提交：同一 storyboard 有运行中任务时拒绝新请求
- **部署约束**：asyncio.Queue 是进程内队列，`uvicorn` 必须单 worker 部署；若将来要多 worker，改为 `sys_task` 表轮询

### 4. 认证与安全
- JWT 用 `python-jose`，密码用 `bcrypt` 直接调用（**不用 passlib 1.7.4**，与 bcrypt 4.x 不兼容会崩）
- API Key 用 `cryptography.Fernet` 加密入库
- 所有文件路径经 `core/path_guard.py` 校验，防 `../` 遍历
- 静态资源 URL 签名，避免未授权访问

---

## 十、前端设计

- 核心 `EpisodeStudio.vue`：四阶段跑马灯 + 面板切换 + 步骤记忆
- Pinia 四 store：drama / agent / task / settings
- **`useSse.ts` 必须用 `fetch + ReadableStream` 手动解析，不能用 `EventSource`**——EventSource 只支持 GET 且无法携带 Authorization header，JWT 鉴权下必然 401
- `useTaskPolling.ts` 轮询任务状态
- 设置页：AI 服务配置、模型选择、风格预设、提示词/技能在线编辑
- 复刻原项目交互细节比自行设计更快，参考 `frontend/app/views/drama/episode.vue`

---

## 十一、实施路线图

| 阶段 | 内容 | 验收标准 |
|---|---|---|
| 0 | 工程骨架 + 19 工具注册表测试 | `uv run pytest` 通过，`uv run ruff check` 无错 |
| 1 | FastAPI + Vue3 + SQLite 通 CRUD | 服务可启动，剧集/分集增删改查通过 |
| 2 | 21 张表 + 设置页 | API Key 加密入库，agent_bindings 可编辑 |
| 3 | LLM：剧本改写 + 资产提取两个 Agent | SSE 流式输出，数据落库正确 |
| 4 | 生成链路：接 1 家生图 + 1 家生视频 | 队列 + 轮询 + 下载落盘跑通 |
| 5 | 分镜 + 合成 | 分镜拆解 Agent + FFmpeg 拼接字幕 |
| 6 | 打磨 | 断点恢复、i18n、并发限速、部署脚本 |

---

## 十二、风险与注意事项

- **提示词不可重写**：11 份文件是质量命门，只做迁移不做"优化"
- **工具名逐字一致**：19 个名字以提示词为准，改名前先改测试
- **路径遍历**：设置页可编辑路径，加载器必须 resolve + 前缀校验
- **SSE 鉴权**：用 fetch 流式，不用 EventSource
- **多语言文案**：界面 i18n 与 AI 生成语言是两套机制，别混为一谈
- **公网资源**：视频模型引用本地参考图需公网地址（对应原 `PUBLIC_BASE_URL`）
- **重复计费**：失败任务恢复前先确认原任务状态，避免二次扣费
- **上下文膨胀**：技能 references/ 类资源不要全部注入 system prompt
- **版权合规**：生成内容需过内容审核

---

## 十三、当前进度

- [x] 调研参考项目，确定技术选型
- [x] 确定目录结构与目录分层设计
- [x] 迁移 11 份中文提示词/技能到 `backend/workspace/`
- [x] 工程规范化审查：修正 3 处 P0、补 19 工具注册表、采用标准 src 布局
- [x] 阶段 0：工程骨架 + 19 工具注册表测试（3 passed）
- [x] 阶段 1：FastAPI + Vue3 + SQLite 通 CRUD（7 passed，前后端联调）
- [x] 阶段 2：21 张表 + 设置页（API Key 加密入库、agent_bindings 可编辑，14 passed）
- [x] 阶段 3：剧本改写 + 资产提取两个 Agent（SSE 流式 + 工具落库，19 passed）
- [x] 阶段 4：生成链路（适配器层 + 分通道队列 + 轮询阶梯 + 安全下载 + 落盘入资产，
      mock 通道端到端跑通、启动恢复验证通过，82 passed）
- [x] ffmpeg 已就位：imageio-ffmpeg（清华源 4 秒装好）自带 ffmpeg 9.0.2，
      含 libass/libfreetype/libx264/aac/concat/subtitles，中文字幕实测渲染正确
- [x] 阶段 5：分镜拆解 + 合成（read_storyboard_context / save_storyboards /
      update_storyboard 三个工具；break-storyboards SSE；分镜 REST 查询与编辑；
      compose 服务按实际片长排字幕时间轴、统一分辨率帧率后 concat 并烧录 ASS；
      前端新增「分镜拆解」阶段与真实「合成导出」面板，100 passed）
      ⚠ 真实生图/生视频仍需填模型 ID 与有效额度；本机豆包 Key 额度已用尽
- [x] 阶段 6：打磨（断点恢复细化、i18n、并发限速、部署脚本）
      断点恢复：`sys_task.poll_attempts` 落库 + 阶梯按"任务创建至今"的真实时长续档
      （重启后不再从 5 秒刷起）；超过 `TASK_RECOVER_MAX_AGE_HOURS` 置 TASK_EXPIRED，
      不再接管早已过期的供应商任务；队列关闭/停用时恢复流程直接跳过。
      并发限速：通道级 RPM 间隔（`ChannelRateLimiter`）+ 429 指数退避重试，
      且只对"确定没被受理"的请求重发——计费的 POST 遇 5xx 绝不盲重试，
      额度用尽（SetLimitExceeded）也不重试。
      i18n：界面文案全量抽到 `locales/zh.json` 与 `en.json`（含 Element Plus 内置文案、
      路由标题、请求拦截器提示），语言持久化并同步 `<html lang>`。
      部署：`backend/Dockerfile`（含 ffmpeg + Noto CJK）、`frontend/Dockerfile` +
      `docker/nginx.conf`（`/api/v1/agent/` 关缓冲以保 SSE 透传）、`docker-compose.yml`、
      Makefile `check` 目标、README 部署约束表。114 passed。

## 真实文生图接入（2026-12-10）

- 模型：`doubao-seedream-4-0-20260415`（火山方舟 `POST /api/v3/images/generations`，
  与文本模型同一把 Key，配置存 `ai_service_configs` id=4，密钥仍为 AES 加密入库）。
- 实测确认的接口契约：`size` 接受预设 `2K`（回 2848x1600）与显式宽高
  `1728x2304`（原样返回）；`image` 数组可传 data URL 做参考图生图，
  与现有适配器 `build_generate_request` 的 payload 完全一致，无需特殊分支。
- 因此只补两处产品化细节：
  1. **按目标类型给默认尺寸**（`IMAGE_DEFAULT_SIZE`）：人像/造型 `1728x2304` 竖版、
     道具 `2048x2048` 方图、场景与分镜 `2K` 横版。原先一律 `2K`，人像会出 16:9
     横图，裁进竖屏成片构图就废了。
  2. **格式归一**：ffmpeg 读静态图走 `image2` demuxer（还把 PNG 当 mjpeg 流），
     `format` 字段被写成 `image2`；改为按后缀回填 `png/jpeg/webp`。
- 实测链路：`POST /tasks/images` → 队列 → 提交 → 下载 → probe → assets →
  回填 `characters.image_url`，10 秒内 completed，落盘 1728x2304 PNG，
  静态 URL 200（前端代理同样 200）。
- 生视频：**暂缓**（用户决定先放着）。链路上位就绪：新增 video 配置填模型 ID 即可，
  可选「额外参数」JSON 透传 `resolution`/`ratio`；设置页新增「设为默认」开关，
  避免新增配置后旧配置仍被选中。

## 真实生视频接入（2026-12-10）

用户提供模型 ID `doubao-seedance-1-0-pro-fast-251015`、复用文本模型 Key，并给出接口示例。
**结论：代码与配置就绪，但该账号暂时调不通，属账号侧开通问题。**

### 一、账号侧实测（用同一个 Key）

| 模型 ID | 生成接口返回 |
|---|---|
| `doubao-seedance-1-0-pro-fast-251015` | 404 `InvalidEndpointOrModel.NotFound`（型号已下线/不再受理） |
| `doubao-seedance-2-0-260128` | 404 `ModelNotOpen` |
| `doubao-seedance-2-0-fast-260128` | 404 `ModelNotOpen` |
| `doubao-seedance-2-0-mini-260615` | 404 `ModelNotOpen` |
| `doubao-seedance-2-5-260628` | 404 `ModelNotOpen` |
| `doubao-seedance-2-5-flash-261115` | 404 `ModelNotOpen` |

用 `GET /api/v3/models` 查得：上述模型都在账号的可见清单里（`domain=VideoGeneration`），
说明 ID 没写错，是「可见但未开通」。参考项目 2026-12-05 的报告也记录了同一个 404。
探测用「非法 duration=1」发起，未开通的模型直接 404、不产生生成费用。

### 二、修掉的真问题：参数位置随代际不同

方舟视频参数有两套写法，写错**不报错**，只会被当成提示词静默忽略（出默认时长/默认分辨率）：

- Seedance 1.x：`--resolution 1080p --duration 5 --watermark true` 写在 `content[].text` 尾部
- Seedance 2.x：`duration / resolution / ratio / watermark / generate_audio` 是请求体顶层字段

适配器改为 `_param_style(options, model)`：按模型名判断（`doubao-seedance-1-*` → text，
其余 → body），可用配置项 `param_style` 强制覆盖。之前一种写法打天下，换成 2.x 就会静默失效。
另补：首帧任务的 `ratio` 强制 `adaptive`（2.x 文档硬约束，否则 `TaskTypeConstraint`）。

### 三、顺手修的隐藏 bug：配置级额外参数根本没生效

`_build_request` 此前只从 `sys_task.params` 取 resolution/ratio，**配置表 settings 里的
额外参数在 `get_media_config` 之后被丢掉了**（设置页填了等于没填）。新增
`media_options(config_options, params)` 做白名单合并（任务级覆盖配置级），并补测试防退化。

### 四、错误提示按原因分开

404 有两种原因，之前统一提示"模型未开通或 ID 错误"。现在：
`ModelNotOpen` → `PROVIDER_MODEL_NOT_OPEN`「账号尚未开通该模型，请到控制台开通」；
其他 404 → `PROVIDER_MODEL_NOT_FOUND`「模型 ID 无效或该型号已下线」。

### 五、验证

配置 id=5 建好（video / ark / 是模型 ID / Key 尾号 c550 / settings `{"resolution":"720p","ratio":"16:9"}`），
任务 11 走完整链路：创建 → `video:ark:5` 通道 → 提交 → 404 → 任务 failed 且带可操作提示，
证明队列、通道限速、参数合并、错误映射都正常。后端 130 passed、ruff 全过。
待账号开通后，只需把配置里的模型 ID 换成开通的那个（2.x 会自动切 body 写法）。
