# 第二阶段UI算法说明与验收报告

日期：2026-11-24。工作区：`C:\Users\dell\.codex\worktrees\phase2-recognition-ui\EMR-Platform`。分支：`feature/phase2-recognition-ui`，起始HEAD：`8c06d4f`。本轮只修改`ui/src/modules/recognition/`，不提交、不推送。

## 页面结果与数据口径

03识别精度仅保留以下两项评价指标，数值读取已冻结结果的前端只读快照，不从当前事件数量推算，也不更改历史实验。

| 指标 | 显示值 | 分子/分母 | 含义 |
|---|---:|---:|---|
| Top-1识别准确率 | 91.11% | 328/360 | 360条已知设备合成测试录波中，拒识前第一候选身份正确328条 |
| 接受身份精确率 | 70.06% | 117/167 | 全部167条被接受的身份结果中，正确117条 |

两项指标均来自独立合成受控测试，不代表真实IQ数据上的物理辐射源身份识别准确率。真实IQ身份识别准确率仍为`not_evaluable`，缺少独立物理身份真值。

冻结实验：`F:\emitter_detection\outputs\identity_confidence_stage3\candidate_evidence_v3`，方法键`evidence_v3__beta`。指标源`evaluation_completed.json`，计数同时核对既有`identity_confidence_stage3\final_recommendation.md`。

- 冻结时间：`2026-11-24T13:00:27.105067+00:00`。
- 指标源SHA-256：`61a6d4d0597136d4316cedb60a2c27c8b89405ca6698b776b20b7115646c99ae`。
- 模型SHA-256：`ef46ebcb3ad75f31ce318b8d2ba67d2e56d2b9f071cd34d3e9f85aae88e701f8`。
- 前端快照：`frozenIdentityEvaluation.json`，页面可展开“冻结结果来源与版本”查看。

原平台旧受控数据包属于其他版本，未覆盖它们，也未把其旧指标改写成上述值。新卡片明确标注独立的冻结实验版本；切换真实事件版本不改变这组实验指标。

03不再呈现匹配置信度、概率、证据充分度、候选区分度、概率差、分布/分箱、Brier、ECE、校准图表及其他辅助评价指标。历史研究目录、模型与原始数据保留；本轮开始前已有的旧组件文件也保留，但活动工作台不再引用旧指标组件。详情对历史辅助指标作展示过滤，原始结果下载入口仍保留，原数据内容未改动。

## 三个子任务的实际算法

以下核查均直接读取`F:\emitter_detection`当前源码、模型元数据和既有结果；前端不执行IQ算法，也未重新训练或推理。用户列出的`scripts/detect.py`、`modulation.py`、`spectrum.py`、`measure.py`、`main.py`在当前目录不存在，实际入口与实现如下。

| 子任务/路线 | 输入 | 当前核心算法 | 输出 | 流程作用 |
|---|---|---|---|---|
| 01默认真实IQ流程 | 交织IQ及XML采集元数据 | STFT、CA-CFAR/全局能量门限、连通区域；TorchSig XCiT；随机森林 | 事件起止、调制类型、信号类型及分类/边界状态，CSV/JSON | 从录波定位信号并进行两类模型预测 |
| 02完整测量流程 | 复数IQ事件片段、采样率、接收调谐及数字频移 | Welch PSD、相位差或扣噪谱质心、半功率交点、RMS | RF中心频率Hz、3dB带宽Hz、ADC RMS/dBFS和质量标志 | 提供可追溯工作参数，界面换算为MHz/kHz |
| 03冻结合成实验 | 合成IQ与独立设备登记原型 | BPSK盲重建/登记代理匹配；LightGBM排序与候选支持；独立接受判定 | sim_device候选排序、接受状态及合成测试指标 | 评价受控设备身份可分性 |
| 03当前真实IQ候选路线 | 已有IQ实测RF与SQL固定/移动目标记录 | 频率兼容候选筛选、按频差排名 | Top-1/2/3 StationID、来源及未验证状态 | 参考库目标关联，不能确认物理发射机 |

### 01 信号识别

实际入口：`scripts/run_all.py`，端到端结果入口`scripts/run_association_e2e.py`。当前展示e2e结果可追溯到`outputs/identification_validation/end_to_end/event_results.csv`。核心检测实现为`src/detection/cfar.py`。

1. 复数IQ经双边STFT、FFT移位获得时频功率图，默认FFT长度1024、重叠50%。
2. 频率轴使用CA-CFAR参考单元与保护单元自适应门限，并有基于全局能量背景的经验分支；闭运算后使用连通区域提取，经大小/时长过滤形成事件和截断信息。
3. 事件IQ送入`src/classification/pretrained.py`的TorchSig XCiT 1D预训练模型。使用`models/xcit.ckpt`、61类别，多窗口RMS归一化后汇总预测；模型未接受类别时保留unknown。YOLO仅在部分流程辅助验证，不是默认CFAR检测器。
4. `src/classification/train.py`的`RandomForestClassifier`模型读取`models/classifiers.joblib`，针对IQ特征预测数字/模拟通信等信号类型。该模型训练域为合成数据，不能视为已有真实分类真值。

输入由`src/data/inventory.py/read_iq`解析：小端交织I/Q int16或float32，转换为complex64；int16按32768归一化，float数据按其原尺度读取。XML提供采样率、接收中心频率和源时钟信息。输入为只读内存映射。

当前结果模型标签为`TorchSig_v1.1.0_asset_XCiT_61class`；类别顺序依据v0.6.1的61类映射推定，存在权重/类别版本映射风险与真实域偏移风险。页面保留模型冲突、映射风险和unknown/not_inferred，SQL类型不会填补IQ模型输出。

**版本例外：**

- `survey`由`scripts/research_iq_identity.py`生成，只在非重叠调查窗口中进行Welch谱峰调查，未执行XCiT或随机森林分类；不能称为默认CFAR完整检测。
- `station_stage6`由`scripts/run_station_identification.py`生成，在STFT检测基础上增加分裂检测、脉冲种子、受保护边界扩展和跨块关联；分类受处理预算限制，未处理记录保留not_inferred。
- 右侧算法说明按当前结果版本切换，并在展开区显示选中事件保存的模型版本。

### 02 参数测量

实现：`src/measurement/parameters.py`，增强与质量包装为`uncertainty.py`、`quality.py`。

**中心频率：**Welch双边PSD估计（段长不超过16384、半段重叠），估计并扣除噪声，平滑PSD。窄带分支使用相邻复采样的相位差估计频率；宽带分支使用扣噪谱质心。叠加接收中心频率和数字频移得到实际RF中心频率。PSD峰值及抛物线插值存在于实现中，但不是所有事件最终中心频率的唯一方法。接收机调谐频率和实测RF频率分开显示。

**3dB带宽：**在平滑PSD上以峰值半功率为门限，求左右包络交点并线性插值，两交点频率之差为3dB带宽。多谱瓣/断续包络会标记质量问题。99%占用带宽和检测框宽度是其他字段，不能代替3dB带宽。增强包装保留原有3dB测量，附加带宽候选不会自动覆盖默认值。

**幅值：**计算`sqrt(mean(abs(iq)**2))`为归一化ADC RMS，另存`20*log10(RMS)`的dBFS值。无绝对功率标定，不能转换或宣称为真实dBm。前端保留源单位和未校准状态。

**质量输出：**分辨率受限、未校准、RF越界、多谱瓣/可能混合、参数窗口截断等标志独立保留。`survey`仅保存谱峰频率候选，无完整3dB和幅值，右侧明确说明缺失，不补填。

### 03 识别精度

**最终91.11%合成实验与真实StationID候选不是同一算法。**

冻结模型对象已只读核查：物理排序分支`kind='bpsk_reconstruction'`，其`estimator=None`，采用登记压缩代理距离；基础模型为`LGBMRanker`（`rank_fused15_s47`），候选支持模型为两个`LGBMClassifier`。不能把研究中存在的RF/CatBoost分支或历史4维累积量、KNN、协方差相位方法统称为此次最终方法。

- **BPSK盲波形重建：**`src/identification/bpsk_reconstruction_stage3.py`从观测IQ进行非圆性判别、符号节奏与偏移搜索、盲比特/波形重建、FIR及径向压缩拟合，提取组合压缩代理。该代理不是已独立标定的物理功放参数。
- **候选登记代理匹配：**`src/identification/competition_identity_stage3.py/predict_model`对有效BPSK代理按登记原型中位数/尺度计算归一化距离相似度并排序；不依赖测试真调制标签选择分支。其他适用情形回退到LightGBM Ranker候选级特征排序。
- **候选支持与接受：**`scripts/fuse_candidate_evidence_stage3.py`结合两个LightGBM配对模型的支持信息进行独立接受判定，保留物理排序。冻结方法名包含beta接受模块；本轮只核对其来源，不修改模型或在UI展示其概率、校准结果及辅助指标。
- **Top-1计算：**只看已知测试录波拒识前第一候选，正确328条/全部360条=91.11%；不是接受精确率，也不是每条真实事件的身份概率。

**真实IQ当前路线：**`src/identification/root_cause_sql.py/rank_sql_targets`读取实测RF与SQL参考频率，按兼容范围筛选，再按绝对频差升序、同频按StationID稳定排序。已有原始分数为`1/(1+abs(频差Hz)/1000)`，无概率意义；UI保留已保存顺序并移除分数展示，不重新排名。H0/H8时间假设、接收节点映射未独立确认，SQL参考带宽也不能默认等于IQ的3dB带宽；没有已确认StationID指纹登记库，因此不能把合成指纹模型直接用于真实StationID确认。

例：当前e2e版本`e2e_capture_01_00`来自`IQREC-08-28-26-15h02m50s522.iq`，保留Top-1 `20260828:293`、Top-2 `20260828:356`、Top-3 `20260829:46`。它们是未验证候选，不改为verified_identity。不同事件版本的候选可以不同，前端不以重点案例全局替换各版本原始结果。

## 修改文件清单

以下是本轮相对开始时内容新增/修改的文件，均在允许目录内；精确清单见`artifacts/ui-simplification-20261124/freeze_verification.json`。

| 文件 | 修改用途 |
|---|---|
| `.gitignore` | 忽略本模块生成的验收产物 |
| `components/RecognitionWorkspace.vue` | 新03入口、共享算法区、详情展示过滤 |
| `components/IdentityAccuracy.vue` | 两项冻结指标、当前事件候选和SQL参考库 |
| `components/AlgorithmRoute.vue` | 共享上下文内的任务/版本算法说明 |
| `algorithmDescriptions.ts` | 实际算法、输入输出、版本例外 |
| `identityResults.ts` | 候选白名单展示、严格历史回退关联、CSV和展示过滤 |
| `frozenIdentityEvaluation.json` | 冻结指标与来源哈希快照 |
| `styles.css` | 识别域内指标层级、候选滚动和算法区域样式 |
| `tests/accuracy.test.mjs` | 候选保留、域/文件隔离、展示过滤、CSV等回归 |
| `tools/verify_freeze.py` | 冻结区域哈希读取/比对，输出只写本模块 |
| `README.md` | 当前活动页面和历史兼容行为说明 |
| `recognition_ui_algorithm_explanation.md` | 本报告 |

开始前已有的README、工作台、样式等修改以及未跟踪旧组件/适配器/测试均已做字节快照。未删除历史旧组件，不覆盖其未提交内容；本轮不修改原有FeatureLibrary、旧指标组件、labels、resultAdapter或confidenceAdapter。

## 验收记录与复现

运行于独立源码预览`http://127.0.0.1:5174/`，沿用已有8770 API读取已导入数据。未导入新后端结果、未写runtime、未启动新算法推理。正常浏览器视口850×891，截图未通过扩大视口掩盖布局问题。

| 检查 | 结果 |
|---|---|
| 03评价卡片 | DOM精确计数2，91.11%/328/360及70.06%/117/167 |
| 合成范围与真实准确率 | 显式合成声明；真实not_evaluable |
| 旧指标UI | 03正文、展开来源、候选详情中未发现被移除指标，旧视图入口已移除 |
| 当前候选 | 3300事件Top-1/2/3及原始IQ、版本、来源保留 |
| 搜索与参考库 | 搜索capture_01得到1条；参考库筛选20260828:293显示3300MHz/125000Hz SQL记录 |
| 事件跨页联动 | e2e_capture_01_00切换01→02→03，事件与IQ保持 |
| 算法切换 | 01/02/03对应说明；survey明确未分类/未完整测量；station_stage6显示种子与扩展分支 |
| 版本切换 | e2e、survey、station_stage6可加载；冻结卡片不随真实事件版本改变 |
| CSV导出 | 03筛选候选1行、01筛选1行、02当前7行均完成浏览器下载并核查内容 |
| 浏览器控制台 | 源码预览未见error日志 |
| 其他阶段 | 已有8770完整平台的重建/预测入口只读访问正常，当前无关联结果；未运行其计算，未宣称完成数据级验收 |
| 域边界与类型检查 | `check:recognition`通过 |
| 模块测试 | `test:recognition`共23项通过，含原测试 |
| 前端构建 | `build:recognition`通过；保留既有chunk体积提示，未改全局配置 |

命令在当前工作区根目录执行：

```powershell
npm --prefix ui run check:recognition
npm --prefix ui run test:recognition
npm --prefix ui run build:recognition -- --outDir src/modules/recognition/artifacts/ui-simplification-20261124/build --emptyOutDir
& 'C:\Users\dell\.conda\envs\emitter_detection\python.exe' -X utf8 ui/src/modules/recognition/tools/verify_freeze.py after
```

截图：`artifacts/ui-simplification-20261124/01-signal.jpg`、`02-parameters.jpg`、`03-accuracy.jpg`。日志：`check.log`、`tests.log`、`build.log`。下载CSV副本与核查结果保存在同目录。

构建产物完整归档为`build.zip`。现有边界检查递归扫描所有源目录下的CSS，第一次复查将本模块构建产物中的公共样式误作业务源码，失败日志保留为`check-before-build-archive.log`。未修改冻结的检查器或配置；完整构建先归档，再将展开副本的生成CSS追加`.generated`后缀，避免产物进入源码扫描。最终边界与类型检查通过。需要运行构建产物时使用zip内的原始文件。

## 冻结保护

前后哈希对比清单为`freeze_before.json`与`freeze_verification.json`，中文摘要为`freeze_report.md`。范围包括当前工作区识别域以外及F盘主仓的Git跟踪/非忽略文件、算法源码/模型，以及相关历史结果目录中CSV/JSON/Markdown/模型文件。排除工具缓存、依赖、已有构建副本；原始大IQ未全量哈希，本轮仅读取其已有索引，不打开写入。保护范围及具体文件SHA可在清单审计。

最终核对2260个冻结文件，变更/删除0、新增0，检查通过；详见最终哈希报告。本轮没有对冻结区域发出写入命令。所有构建、截图、日志、脚本和报告输出均限制在当前识别模块，浏览器原生CSV下载副本另位于用户Downloads中。保留历史改动，无commit或push。

## 向导师汇报的结论

Top-1识别准确率91.11%，接受身份精确率70.06%，两项均来自独立合成受控测试。真实IQ身份识别准确率仍不可评估。界面不再展示置信度相关指标，仍展示真实事件的StationID候选及来源。三个子任务的右侧说明现已分别解释检测/分类、参数测量、受控身份研究和真实SQL关联的实际算法及适用范围。
