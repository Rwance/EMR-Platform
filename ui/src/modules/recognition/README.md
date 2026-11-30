# 识别分类与参数估计 UI

本目录由本任务开发者独立维护。公开入口index.ts/Module.vue，登记信息manifest.ts，页面在components，接口适配api.ts，测试在tests。

允许依赖本目录和../../shared；禁止引用兄弟任务或../../app内部实现。业务状态留在本域；跨阶段只发送shared/contracts/platform.ts定义的引用与事件。样式使用.recognition-workspace限定作用范围。

项目根目录命令：

- npm --prefix ui run dev:recognition
- npm --prefix ui run check:recognition
- npm --prefix ui run test:recognition
- npm --prefix ui run build:recognition

开发端口及协作、公共层维护方法见ui/README.md。常规业务页面修改不需要编辑App.vue、总登记表或其他任务目录。

## 完整平台交付入口（2026-11-25修正）

最终验收使用Python平台提供的完整构建：在当前隔离工作区根目录运行`npm --prefix ui run build`，由现有`python run_platform.py`服务读取`ui/dist`。当前隔离完整平台地址为http://127.0.0.1:8770/，读取已经登记的真实结果；主仓与其他服务未修改。

5174以及`dev:recognition`、`build:recognition`只装配第二阶段，属于单域调试入口，不能作为完整平台交付地址。它们按既有设计仅显示一个阶段，不表示第一/第三阶段源码缺失。完整构建使用现有`app/registries/platform.ts`同时装配三个阶段，不需要修改冻结导航或登记表。原导航短名称“态势重建”“短时预测”沿用基线。

本轮基线审查、备份、完整平台截图、浏览器回归、Git差异及冻结核验位于`artifacts/full-platform-repair-20261125/`。未commit、未push；全部源码业务差异仍限定在本识别目录。后续合入只审查本目录的源码/测试/文档，不提交artifacts、ui/dist、算法数据和运行数据库。

## 真实结果导入

使用现有“导入已有结果”按钮，可多选不同实验版本的JSON。`recognition-results-v1`沿用平台现有HTTP导入、不可变版本索引和分页接口；不增加后端接口。真实包的dataset_id、experiment_version、event_id共同确定事件键。跨页共享选择，刷新保留当前版本仍存在的事件。源文件路径仅存在于用户导入的数据，不写入正式代码。

可选测量缺失为null，保留unknown与not_inferred；仅模型原始输出用于分类。接收调谐、实测RF、SQL参考频率及3dB/99%/检测框带宽分开。源时间未经明确确认时不做时区换算。模型冲突与XCiT映射风险保留提示。完整原始字段可在详情中查看，当前筛选结果可导出CSV。

### 独立受控实验格式

模块内另支持`recognition-controlled-v1`：data_category必须为synthetic_controlled；experiment_version、source_file、source_sha256、protocol、protocol_source声明原始来源；metrics为每个方法一行的原始指标，字段为scope、method、is_main、closed_top1、CCR、known_FRR、unknown_FAR、OSCR、known_samples、unknown_samples；end_to_end为按方法保留的逐源结果，含known、correct、rejected。指标为0到1原值，不在前端重新训练或校准。

受控结果只保存于本浏览器专用IndexedDB，包含外部计算结果，不保存IQ数组。相同版本不同内容拒绝覆盖。历史导入契约与存储继续保留；当前页面不展示历史受控指标面板。真实事件由平台独立运行数据目录持久保存。

导入缺少必要ID/时间的记录时拒绝，缺少可选参数时保留缺失；合成设备事件不得混入真实包。格式说明不包含真实观测或机器路径。


## 闭集Top-1识别与算法说明（2026-11-30）

03页面仅保留Top-1评价卡片。只有明确选择冻结合成评估版本时读取91.11%（328/360），当前事件版本未关联评估时显示“暂无Top-1评估结果”；切换事件版本清空评估选择。冻结数据与源SHA仍保留，不写入每条真实事件的身份字段。真实IQ身份准确率保留not_evaluable。

事件结果保留Top-1/2/3 StationID、真实IQ、来源、版本及身份状态，候选顺序沿用已有结果，不重新评分。旧`identity-confidence-v1`导入和IndexedDB只为历史数据兼容保留；只有严格事件键与规范化IQ路径一致的真实候选可作为缺少原生候选时的回退。旧指标组件不在活动页面引用，历史模型与结果不删除。详情展示过滤辅助评价字段，完整原始结果仍可通过原下载入口获取；候选CSV仅导出身份及溯源字段，01/02原事件CSV导出保持。

右侧`AlgorithmRoute.vue`随任务、当前实验版本和选中事件更新，内容来自`algorithmDescriptions.ts`；survey与station_stage6有专门说明。实际代码核查、数据口径和验收见`recognition_ui_algorithm_explanation.md`。

本次沿用独立预览http://127.0.0.1:5174及8770现有只读API；不改main和后端。构建输出限制在本模块：

```powershell
npm --prefix ui run build:recognition -- --outDir src/modules/recognition/artifacts/ui-simplification-20261124/build --emptyOutDir
```

截图、检查日志及哈希清单位于`artifacts/ui-simplification-20261124/`；该目录被本模块`.gitignore`忽略。冻结校验工具只读取冻结区域，输出写入本模块。
`identityResults.ts`及算法工程第（3）项的`closed_set_top1.py`均以原候选排名作闭集决策，不使用分数、概率或历史拒识状态门控。有效事件有候选即输出Top-1；无有效候选或必需字段缺失时返回unavailable。03新增内部闭集CSV/JSON导出，原01/02导出和真实源JSON导入保持原样。详细验收见《闭集Top1识别模式修改与验收报告.md》。
