"""交付前端静态资源：输入dist目录/HTTP路径，输出缓存策略与界面版本，不改动计算和数据。"""
from __future__ import annotations

import errno
import json
from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles

REVALIDATED_FILES = frozenset({".", "index.html", "map-display.json", "ui-build.json"})
WINDOWS_INVALID_FILENAME = 123


def frontend_version(directory: Path) -> dict[str, str] | None:
    """读取构建清单，缺清单时返回None；用于界面交付核对，不替代算法版本。"""
    manifest = directory / "ui-build.json"
    if not manifest.exists():
        return None
    return json.loads(manifest.read_text(encoding="utf-8"))


class FrontendFiles(StaticFiles):
    """入口和配置禁止复用旧响应；非法Windows文件路径返回404而非服务器500。"""

    async def get_response(self, path: str, scope: dict) -> Response:
        """按Starlette静态接口返回资源；只处理非法文件名，其他I/O故障保留原异常。"""
        try:
            response = await super().get_response(path, scope)
        except OSError as error:
            if error.errno == errno.EINVAL or getattr(error, "winerror", None) == WINDOWS_INVALID_FILENAME:
                raise HTTPException(status_code=404, detail="无效页面地址，请访问平台首页") from error
            raise
        if path in REVALIDATED_FILES or path.endswith("/index.html"):
            response.headers["Cache-Control"] = "no-store"
        return response
