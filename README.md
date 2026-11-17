# 电磁态势融合重建平台

基于 Python、FastAPI、SQLite 和 Vue 的本地电磁观测处理平台。保留频谱占用分析、区域场强融合、辐射源轨迹处理，以及数据导入、任务控制、来源查询、历史版本、地图、动态回放和结果导出。

本仓库为源码版，首次启动是空工作台。原始采集数据、生成的仿真数据、数据库、历史结果、Python环境、node_modules和前端构建产物均不随仓库提交。

## 安装与启动

当前统一启动器支持 Windows x64、Python 3.11。前端需要 Node.js 与 npm；本次验证使用 Node.js 24.19.0。首次安装需要网络，日常计算无需网络，卫星瓦片另需网络。

在仓库根目录的 PowerShell 中执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/install.ps1 -WithTests
python run_platform.py
```

打开 <http://127.0.0.1:8768/>。运行窗口按 Ctrl+C 停止 API 和单工作进程。可改端口或运行数据目录：

```powershell
python run_platform.py --port 8876 --data-dir "E:/EMR运行数据"
```

也可手动安装：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
python run_platform.py
```

Python包使用可编辑安装，配置和前端通过仓库路径访问；请保留完整目录结构。当前不是可脱离仓库独立安装的wheel产品。

## 使用

1. 在三个模块中选择任务，点击顶部“数据导入与计算”，选择文件或文件夹并导入。
2. 检查时间、频率、校准、坐标及任务选项，点击“运行本任务全链路”。任务可暂停、继续、取消或重试。
3. 查看结果、质量限制和来源证据，通过“历史版本”切换结果，通过“导出”生成校验结果包。

服务端原件目录默认不登记。如需原地读取大文件，复制 `deployment.example.json` 为 `deployment.json`，填写实际 `raw_data_roots` 路径后重启。浏览器上传不需要这项配置。

详见 **[平台操作与代码目录说明](docs/平台操作与代码目录说明.md)**，字段和单位见 **[输入格式](docs/input_format.md)**。

## 仿真代码

独立生成器保存在 `simulation/`，固定随机种子可重现。仓库仅保存代码，不保存输出：

```powershell
.\.venv\Scripts\python.exe -m simulation.generate --output-dir simulation/output --seed 42 --duration-s 60
```

输出 `observations/`、隔离的 `truth/` 和带SHA256的清单。场强合成量标记未标定，不能用于实测严格模式或官方精度证明。该工具是本次新补的独立生成器；旧生成器已在之前项目清理中删除，本地备份未找到，未声称恢复了旧实现。

## 验证

```powershell
$env:PYTHONUTF8='1'
.\.venv\Scripts\python.exe -m pytest -q
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

依赖外部实测原件的测试默认跳过。需要运行时，设置 `EMR_TEST_RAW_ROOT` 指向具有原采集目录结构的本地数据，再执行pytest。单元测试和少量解析夹具不作为平台自带监测数据发布。

## 数据和结果边界

IQ或端口电平不自动等于电场强度。缺少标定、同步、高度或空间支撑时，平台保留排除原因、缺测和外推状态。二维高度层的三维展示不等于三维体积场重建；工程图、训练拟合或软件测试不代替独立现场精度评估。

后台只监听127.0.0.1。本项目没有面向公网的用户认证及多租户隔离，不应按公网服务直接部署。

## GitHub提交

在此源码目录执行 `git init`、`git add .` 后，按 [上传说明](docs/平台操作与代码目录说明.md#github提交)提交。`.gitignore`排除了运行数据和生成产物；不要添加上一级原工程或原始数据目录。

第三方许可证保存在 `licenses/`，见 [依赖说明](docs/third_party_licenses.md)。自有代码的开源许可证由仓库所有者决定，本次未代为指定。
