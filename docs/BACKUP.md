# 工作室备份与恢复演练

本工具备份配置指定的 SQLite 数据库与整个素材目录。每份快照包含 `ai-drama.sqlite3`、`static/` 和 SHA-256 清单 `manifest.json`。恢复仅写入全新目录，校验失败时不发布恢复结果，不会自动切换运行中的服务。

**先停止业务写入。** 等待 Agent、生成任务和合成任务完成，停止后端。SQLite 快照会包含 WAL 里已提交的记录，但素材文件与数据库无法跨目录同时冻结。请给备份和恢复各预留一份完整数据的空间，避免把备份放进素材目录。

## 本地使用

在 `backend/` 下运行，数据库和素材位置读取 `SQLITE_PATH`、`STORAGE_PATH`，相对配置路径以 `backend/` 为基准。命令中的目标路径相对于当前工作目录，**最后一级目录不能已存在**。以下 PowerShell 示例使用当前时间命名。

```powershell
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$snapshot = "../data/backups/$stamp"
$recovery = "../data/recovery/$stamp"
uv run --frozen python -m app.maintenance backup $snapshot
if ($LASTEXITCODE -ne 0) { throw "备份失败" }
uv run --frozen python -m app.maintenance restore $snapshot $recovery
if ($LASTEXITCODE -ne 0) { throw "恢复失败" }
```

## Docker Compose

在仓库根目录使用与当前部署相同的镜像和 Compose 项目。下例先将快照写入挂载的数据卷，再复制到本机，最后用独立目录演练恢复。执行前确认镜像包含 `app.maintenance`。

```powershell
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
docker compose stop backend
if ($LASTEXITCODE -ne 0) { throw "停止后端失败" }
try {
    docker compose run --rm --no-deps backend python -m app.maintenance backup "/data/backups/$stamp"
    if ($LASTEXITCODE -ne 0) { throw "备份失败" }
} finally {
    docker compose start backend
}
New-Item -ItemType Directory -Force -Path "./data/backups" | Out-Null
docker compose cp "backend:/data/backups/$stamp" "./data/backups/$stamp"
if ($LASTEXITCODE -ne 0) { throw "复制快照失败" }
docker compose run --rm --no-deps backend python -m app.maintenance restore "/data/backups/$stamp" "/data/recovery/$stamp"
if ($LASTEXITCODE -ne 0) { throw "恢复失败" }
```

## 验收与切换

1. 确认命令返回 0，核对备份文件数、最新作品和关键素材。将快照复制到受保护的异机存储，再对异机副本运行一次 `restore`。同卷备份无法应对磁盘故障。
2. 独立保管部署版本、环境配置、原始 `SECRET_KEY`、工作室密码和自定义提示词。工具不额外复制这些文件。数据库中的 API Key 需要原密钥解密，快照本身包含剧本和素材，应加密保存并限制访问。清单用于检测损坏，恢复时仅使用可信来源。
3. 在隔离环境中将 `SQLITE_PATH` 指向恢复目录下的 `ai-drama.sqlite3`，将 `STORAGE_PATH` 指向同目录下的 `static`。演练期间禁用外部模型访问，核对分集、剧本、角色图和成片，检查模型配置可正常解密。不要让演练环境和生产同时消费任务。
4. 真正恢复时停止写入，保留原始数据，确认恢复点后再修改两个路径并重启。Compose 中路径由 `docker-compose.yml` 的 environment 覆盖，需同步调整。回退时恢复旧路径和对应代码版本。记录实际恢复耗时和恢复点。
