"""私有原件测试仅在显式指定数据根时登记读取目录。"""
import json
import os

import pytest


@pytest.fixture(autouse=True)
def register_opt_in_real_data(monkeypatch):
    root = os.environ.get('EMR_TEST_RAW_ROOT')
    if root and 'EMR_RAW_ROOTS' not in os.environ:
        monkeypatch.setenv('EMR_RAW_ROOTS', json.dumps([root], ensure_ascii=False))
