"""静态交付回归：验证缓存与错误路径；使用临时资源，不读取或改写真实观测。"""
import errno
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from emr.frontend_delivery import FrontendFiles, frontend_version


@pytest.fixture
def frontend(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>实际构建入口</html>", encoding="utf-8")
    (tmp_path / "map-display.json").write_text('{"default_basemap":"satellite"}', encoding="utf-8")
    (tmp_path / "ui-build.json").write_text('{"build_id":"delivery-test"}', encoding="utf-8")
    (tmp_path / "assets" / "index-hashed.js").write_text("export{}", encoding="utf-8")
    application = FastAPI()
    static = FrontendFiles(directory=tmp_path, html=True)
    application.mount("/", static)
    return TestClient(application), static, tmp_path


@pytest.mark.parametrize("path", ["/", "/index.html", "/map-display.json", "/ui-build.json"])
def test_entry_and_configuration_cannot_be_reused_from_browser_cache(frontend, path):
    client, _, _ = frontend
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


def test_unknown_script_and_api_return_404_instead_of_html(frontend):
    client, _, _ = frontend
    for path in ("/assets/no-such-version.js", "/api/undefined-endpoint"):
        response = client.get(path)
        assert response.status_code == 404
        assert "实际构建入口" not in response.text


def test_invalid_windows_filename_returns_404_without_hiding_io_errors(frontend, monkeypatch):
    client, static, _ = frontend
    original = static.lookup_path

    def lookup(path):
        if path == "**":
            raise OSError(errno.EINVAL, "invalid filename")
        if path == "broken-device":
            raise OSError(errno.EIO, "disk failure")
        return original(path)

    monkeypatch.setattr(static, "lookup_path", lookup)
    assert client.get("/%2A%2A").status_code == 404
    with pytest.raises(OSError, match="disk failure"):
        client.get("/broken-device")


def test_frontend_manifest_identifies_deployed_build(frontend):
    _, _, directory = frontend
    assert frontend_version(directory) == {"build_id": "delivery-test"}
    (directory / "ui-build.json").unlink()
    assert frontend_version(directory) is None
