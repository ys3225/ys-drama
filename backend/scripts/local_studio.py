"""Run the built Vue studio and API in one local process with the existing project data."""

import socket
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.main import app

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def main() -> None:
    if not (DIST / "index.html").is_file():
        raise SystemExit("请先在 frontend 目录运行 npm.cmd run build")
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 5679)) == 0:
            raise SystemExit("5679 端口正在使用，请先关闭原工作室后再启动，避免并发处理同一项目。")
    app.mount("/assets", StaticFiles(directory=DIST / "assets"))

    @app.get("/studio/{drama_id}/{episode_id}", include_in_schema=False)
    @app.get("/drama/{drama_id}", include_in_schema=False)
    @app.get("/tasks", include_in_schema=False)
    @app.get("/settings", include_in_schema=False)
    @app.get("/", include_in_schema=False)
    async def studio() -> FileResponse:
        return FileResponse(DIST / "index.html")

    # The API normally owns /. Give the Vue home page precedence in this local launcher.
    home = next(route for route in reversed(app.router.routes) if route.path == "/")
    app.router.routes.remove(home)
    app.router.routes.insert(0, home)
    uvicorn.run(app, host="127.0.0.1", port=5679)


if __name__ == "__main__":
    main()
