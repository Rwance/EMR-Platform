# UI三人并行开发说明

本次将三个业务域的UI物理分离。它们仍装配为一个平台，不是三套无关网站。后端目录、算法、评分、原始数据与历史结果均未改变。

## 三人的修改范围

|负责方向|日常修改目录|公开入口|本域API与样式|
|---|---|---|---|
|电磁态势融合重建|src/modules/reconstruction/|index.ts → Module.vue|api.ts、styles/|
|未知辐射源识别分类与参数估计|src/modules/recognition/|index.ts → Module.vue|api.ts、styles.css、labels.ts|
|短时电磁态势预测|src/modules/prediction/|index.ts → Module.vue|api.ts、styles.css、labels.ts|

每域含components与tests。修改页面、筛选、参数、API适配、字段解释和业务样式时，在本域完成，不再修改总App.vue或其他业务域。原第一阶段CalculationWorkbench、CalculationResults等从src根目录迁入重建域。旧Workbench、LegacyApp、AnalysisView和输入预览归重建域legacy，历史入口仍在第一阶段工具栏。

src/app是平台集成层，维护顶部实验选择、三个阶段、明确的版本引用和登记表；不管理模型、事件表、场图或轨迹回放。src/shared是共同维护的HTTP、时间/坐标、地图、图表、抽屉和视觉基础。修改公共层可能影响多个业务域，需要在同一个集成改动中验证相关域，不能为回避协调复制一份地图/坐标算法到业务目录。

## 目录

```text
ui/
  src/
    App.vue                         # 只装配平台壳
    main.ts                         # 公共启动
    app/
      PlatformShell.vue             # 统一平台框架
      WorkspaceEditor.vue           # 实验引用编辑
      usePlatformWorkspace.ts       # 只管理全局引用和阶段
      registries/                   # 总平台/三个单域的公开入口登记
    modules/
      reconstruction/               # 第一人
      recognition/                  # 第二人
      prediction/                   # 第三人
    shared/
      contracts/platform.ts         # 唯一跨域UI契约
      services/http.ts
      components/                   # 图表、图标、抽屉
      maps/                         # 共享空间呈现，不计算重建/预测
      lib/                          # 时间、选择、分页、回放辅助
      styles/                       # 公共令牌/容器/地图样式
      tests/                        # 原有数值和显示不变量测试
  tools/                            # 边界检查与独立性核查
  tsconfig.<domain>.json
```

## 启动与各自检查

用户部署和日常运行仍只有项目根目录的`python run_platform.py`，总平台为http://127.0.0.1:8768/。以下npm命令只用于前端开发调试；不会另启FastAPI、worker或SQLite。

在项目根目录执行，各人选择自己的一行：

```powershell
npm --prefix ui run dev:reconstruction
npm --prefix ui run dev:recognition
npm --prefix ui run dev:prediction
```

分别访问5173、5174、5175，均只监听127.0.0.1，端口占用会明确失败，不偷偷切换。各自只装配本域，API代理到8768。单域开发入口不能跳到其他域，跨阶段流程到8768总平台验证。可同时运行三个前端开发服务，仍只有原本的一个后端worker。关闭开发终端即可停止对应Vite。

```powershell
npm --prefix ui run check:reconstruction
npm --prefix ui run test:reconstruction
npm --prefix ui run build:reconstruction
```

第二、三人把后缀换为recognition或prediction。独立构建输出到ui/dist-modules/<domain>，不会覆盖正式ui/dist。独立类型检查通过专用登记表只加载本域；其他域即使正在编辑，也不会被带入本域依赖图。独立构建版本指纹同样只覆盖本域、公共层和对应装配代码。

合并后的集成检查：

```powershell
npm --prefix ui run test:shared
npm --prefix ui run test:boundaries
npm --prefix ui run build
```

完整构建输出ui/dist，由Python平台直接提供；无需新增部署启动方法。地理底图资源、真实坐标/高度和模型结果缺失时仍按原限制显示，不生成填空数据。

## 边界与通信

Module.vue接受只读ModuleContext，包含workspaceKey、明确的workspaceRuns和taskSelection。各域内部版本、文件、事件、选中点、分钟和图层状态不得放入平台壳。

业务域通过公开事件发送presentation、task-change、navigate、bind-version、edit-workspace或health。presentation带来源stage，平台拒绝非当前阶段的迟到更新。重建和预测共享对应子任务选择；识别三个子页保留本域event_key。阶段关联使用版本引用和API，不允许prediction直接导入reconstruction的页面。

边界检查会拒绝：业务域引用兄弟域或app；shared反向依赖业务域；app越过index.ts/manifest.ts引用业务内部组件；散放在src根的业务代码；不带本域根前缀的外置业务样式。检查使用现有Vite依赖中的PostCSS解析样式，无新增安装。旧全局CSS已按归属拆分并限定作用范围，不能恢复全局aside/main规则污染其他域。

## 提交分工

建议分支名ui/reconstruction、ui/recognition、ui/prediction，日常提交只包含本域目录及本域必要文档。app、shared、package.json、锁文件、Vite配置、公共契约的变更由集成人统一处理；三个开发者不要在各自功能提交里同时修改这些文件。新增普通业务页面不需要编辑总登记表。

当前本地目录没有Git元数据或远端信息，因此本轮没有初始化仓库、创建实际Git分支、提交或推送。此处的分支名是协作建议，代码目录与独立检查已实际实现。建立团队仓库时不要提交node_modules、dist、dist-modules、运行库、原始数据或.cache；本项目.gitignore已排除这些产物。多PC各自使用本地Python环境和运行库，不共享可写SQLite文件。

完整代码结构、安装、操作和GitHub更新步骤见根目录README.md。源码交付不包含本机运行库及历史截图；没有真实识别输出时保留空态，预测基线的适用限制保持不变，不宣称真实精度通过验收。
