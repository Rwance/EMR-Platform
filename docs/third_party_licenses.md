# 第三方依赖

平台自有代码的开源许可证由仓库所有者决定，当前没有代为指定。第三方依赖仍遵循各自许可证。

|组件|用途|许可说明|
|---|---|---|
|Vue 3 / Vite / TypeScript|界面与构建|MIT / Apache-2.0，以依赖包文本为准|
|ECharts 5|图表|Apache-2.0|
|Leaflet|地图|BSD-2-Clause|
|NumPy / SciPy|数组与数值算法|BSD及随包第三方许可|
|FastAPI / Uvicorn / Pydantic|API与服务|MIT / BSD / MIT|
|pyproj|坐标转换|MIT及PROJ随包许可|
|FilterPy|条件轨迹滤波|MIT|

既有完整许可证及NOTICE保存在 `../licenses/`。该目录包含历史安装环境收集的运行、开发及传递依赖许可证；保留这些文本并不表示每个依赖都为运行必需。运行与测试依赖以pyproject.toml、requirements-lock.txt和frontend/package-lock.json为准。

卫星底图依赖外部瓦片服务。底图归属信息在界面中显示；无网络时地图保留数据层和缺失提示。仓库不分发下载的卫星瓦片。
