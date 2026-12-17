"""用独立 Compose 项目验证生产入口、免费生成、导出与停机恢复。"""

from __future__ import annotations

import hashlib
import ipaddress
import os
import secrets
import ssl
import subprocess
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parents[2]
API = "/api/v1"
SCRIPT = "第一幕\n\n  远山初晴。"


def gateway(folder: Path) -> ssl.SSLContext:
    """只为本次回环地址生成证书，信任范围限于测试客户端。"""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=2))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    (folder / "tls.crt").write_bytes(cert.public_bytes(pem))
    (folder / "tls.key").write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    (folder / "default.conf").write_text(
        """server {
    listen 443 ssl;
    ssl_certificate /smoke/tls.crt;
    ssl_certificate_key /smoke/tls.key;
    location / {
        proxy_pass http://frontend:80;
        proxy_buffering off;
    }
}
""",
        encoding="utf-8",
    )
    return ssl.create_default_context(cafile=str(folder / "tls.crt"))


def api(client: httpx.Client, path: str, **payload: object) -> Any:  # noqa: ANN401
    """非空参数表示 POST，空参数表示 GET。"""
    response = client.post(API + path, json=payload) if payload else client.get(API + path)
    response.raise_for_status()
    return response.json()["data"]


def completed(client: httpx.Client, path: str) -> dict[str, Any]:
    """在有限时间内等待生成或合成完成。"""
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        state = api(client, path)
        if state["status"] == "completed":
            return state
        if state["status"] == "failed":
            raise RuntimeError(state["error_msg"])
        time.sleep(0.5)
    raise TimeoutError(path)


def create_preview(client: httpx.Client) -> int:
    """手动录入两镜，使用实际队列和 FFmpeg，禁止提交外部模型。"""
    assert len(api(client, "/settings/bindings")) == 4
    configs = api(client, "/settings/configs?service_type=video")
    assert len(configs) == 1
    config = configs[0]
    assert config["provider"] == "mock" and config["is_default"] and config["is_active"]
    drama = api(client, "/dramas", title="隔离测试", aspect_ratio="9:16")
    episode = api(
        client,
        "/episodes",
        drama_id=drama["id"],
        title="试播",
        episode_number=1,
        video_config_id=config["id"],
        script_content=SCRIPT,
    )["id"]
    tasks = []
    for prompt in ("云开", "日出"):
        shot = api(
            client,
            "/storyboards",
            episode_id=episode,
            video_prompt=prompt,
            description=f"旁白：{prompt}",
            duration=2,
        )
        task = api(
            client,
            "/tasks/videos",
            storyboard_id=shot["id"],
            prompt=prompt,
            duration=2,
            config_id=config["id"],
            config_updated_at=config["updated_at"],
        )["task"]
        assert task["provider"] == "mock"
        tasks.append(task["id"])
    for task_id in tasks:
        completed(client, f"/tasks/{task_id}")
    assert all(s["video_url"] for s in api(client, f"/storyboards?episode_id={episode}"))
    jobs = f"/compose/episodes/{episode}/jobs"
    for count in (1, 2):
        job = client.post(API + jobs).raise_for_status().json()["data"]
        state = completed(client, jobs + "/latest")
        assert state["id"] == job["id"] and len(state["history"]) == count
    return episode


def check_history(client: httpx.Client, episode: int) -> dict[str, str]:
    """核对版本、字幕、整段摘要及 HTTP Range 读取。"""
    assert api(client, f"/episodes/{episode}")["script_content"] == SCRIPT
    state = api(client, f"/compose/episodes/{episode}/jobs/latest")
    assert not state["published_url"] and len(state["history"]) == 2
    fingerprints = {}
    for item in state["history"]:
        assert item["preview"] and item["mock_storyboards"] == [1, 2]
        assert (item["width"], item["height"], item["cues"], item["segments"]) == (720, 1280, 2, 2)
        url = item["url"]
        assert url.startswith("/static/generated/compose/")
        video = client.get(url).raise_for_status().content
        part = client.get(url, headers={"Range": "bytes=0-31"})
        assert part.status_code == 206 and part.content == video[:32] and b"ftyp" in part.content
        fingerprints[url] = hashlib.sha256(video).hexdigest()
    assert len(fingerprints) == 2
    return fingerprints


def run(folder: Path) -> None:
    """Compose 只挂载临时卷，重建时切换到恢复目录，结束后清理本次项目。"""
    context = gateway(folder)
    project = "drama-smoke-" + secrets.token_hex(6)
    password = secrets.token_urlsafe(24)
    env = dict(os.environ, STUDIO_PASSWORD=password, SECRET_KEY=secrets.token_urlsafe(36))
    override = folder / "smoke.yml"
    command = [
        "docker",
        "compose",
        "-p",
        project,
        "-f",
        str(ROOT / "docker-compose.yml"),
        "-f",
        str(override),
    ]

    def compose(*args: str, capture: bool = False) -> str:
        """命令参数固定使用本次项目，敏感值只通过子进程环境传递。"""
        result = subprocess.run(
            [*command, *args],
            cwd=ROOT,
            env=env,
            check=True,
            text=True,
            stdout=subprocess.PIPE if capture else None,
        )
        return (result.stdout or "").strip()

    def start(data: str) -> httpx.Client:
        """覆盖生产容器名、环境文件和端口，HTTPS 只绑定随机本机端口。"""
        override.write_text(
            f"""services:
  backend:
    container_name: !reset null
    image: !reset null
    env_file: !reset []
    ports: !reset []
    environment:
      SECRET_KEY: ${{SECRET_KEY}}
      STUDIO_PASSWORD: ${{STUDIO_PASSWORD}}
      SQLITE_PATH: {data}/ai-drama.sqlite3
      STORAGE_PATH: {data}/static
    healthcheck:
      interval: 2s
  frontend:
    container_name: !reset null
    image: !reset null
    ports: !reset []
    healthcheck:
      interval: 2s
  gateway:
    image: nginx:stable-alpine
    depends_on:
      frontend:
        condition: service_healthy
    ports: ["127.0.0.1::443"]
    volumes:
      - "{folder.as_posix()}:/smoke:ro"
      - "{folder.as_posix()}/default.conf:/etc/nginx/conf.d/default.conf:ro"
""",
            encoding="utf-8",
        )
        compose(
            "up",
            "-d",
            "--wait",
            "--wait-timeout",
            "120",
            "--build" if data == "/data" else "--no-build",
        )
        address = compose("port", "gateway", "443", capture=True)
        assert address.startswith("127.0.0.1:")
        return httpx.Client(
            base_url=f"https://{address}", verify=context, trust_env=False, timeout=30
        )

    def login(client: httpx.Client) -> None:
        """验证网关和登录状态。"""
        assert 'id="app"' in client.get("/").raise_for_status().text
        assert api(client, "/health")["status"] == "ok"
        assert client.get(API + "/dramas").status_code == 401
        assert api(client, "/access/login", password=password)["authenticated"]
        assert api(client, "/access/session")["authenticated"]

    try:
        with start("/data") as client:
            login(client)
            episode = create_preview(client)
            original = check_history(client, episode)
            client.post(API + "/access/logout").raise_for_status()
            assert client.get(next(iter(original))).status_code == 401
        print("PASS HTTPS, login/logout, mock x2, 720x1280 previews x2, subtitles, Range")
        compose("stop")
        cli = ("run", "--rm", "--no-deps", "backend", "python", "-m", "app.maintenance")
        compose(*cli, "backup", "/data/snapshot")
        compose(*cli, "restore", "/data/snapshot", "/data/restored")
        compose("down")
        with start("/data/restored") as client:
            login(client)
            assert check_history(client, episode) == original
        print("PASS restored database, script, export history and both video SHA-256 hashes")
    finally:
        if override.is_file():
            compose("down", "--volumes", "--rmi", "local")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请关闭 Python 优化模式，保留验收断言")
    with tempfile.TemporaryDirectory(prefix="drama-smoke-") as temp:
        run(Path(temp))
