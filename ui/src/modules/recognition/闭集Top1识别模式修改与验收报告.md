# 闭集Top1识别模式修改与验收报告

日期：2026-11-30。分支：`feature/phase2-recognition-ui`，HEAD保持`eda7634162591d3eed06910d86c41d0f16da8bac`。工作区为`C:\Users\dell\.codex\worktrees\phase2-recognition-ui\EMR-Platform`，main仍为原始完整平台基准8c06d4f。

## 修改前后逻辑

原系统存在两条路线：真实IQ按SQL频率候选检索、排名，保留candidate_unverified等历史状态；合成研究先产生物理身份排名，再由候选支持/校准及开放集门控决定是否接受，历史结果可能rejected_unknown。原03仅展示候选及两个合成评价指标，未输出统一闭集决策记录。

本轮新增第（3）项决策适配器：先校验事件与候选，再直接取原排名第一名。不修改特征、模型、评分或排序，不重新训练、不读取大IQ重新推理。

```text
事件ID、IQ路径等必要字段有效，且有有效候选
  → recognition_mode = closed_set_top1
  → predicted_top1_identity = 原排名第一的有效身份
  → prediction_status = predicted_unverified
否则 → predicted_top1_identity = null，prediction_status = unavailable
```

闭集输出不读取概率、margin、accepted、历史unknown或拒识阈值。既有开放集函数及历史实验文件不删除、不覆盖；只有显式闭集路线绕过身份拒识。原调制分类unknown不属于身份拒识，01仍按实际模型保留。

unavailable包括：缺少event_id/IQ文件，已标记无效或未检出，真实事件缺少有限实测RF频率，候选列表为空或候选缺有效身份/正排名。适配器处理已解析、已检测输出，不重新解析IQ；上游解析失败应标记event_is_valid=false或detection_status=failed。SQL原候选检索范围未放宽，不对空候选编造身份。

## 排名与并列

真实排序实现仍为`F:\emitter_detection\src\identification\root_cause_sql.py/rank_sql_targets`：实测RF与SQL参考频率筛选，按频差升序和原StationID稳定规则排序；既有分数`1/(1+abs(频差Hz)/1000)`不改变，不是概率。本轮只消费保存的rank。重复rank使用身份ID字典序确定顺序；评分同分但rank不同，沿用原排名，不随机重排。

保留原top_frequency_tie_count及同分竞争，标记“并列候选，身份尚未验证”。293和356同频同分时仍选原第一名293，没有增加区分证据。底层JSON保留ranking_audit，UI不把原评分包装成置信度。

## 三个真实案例

以下同时通过Python闭集适配器、平台TypeScript适配器一致性验证，并在完整平台浏览器选择事件检查：

| 事件 | 实测RF MHz | Top-1 | Top-2 | Top-3 | 状态 |
|---|---:|---|---|---|---|
| e2e_capture_01_00 | 3299.997885 | 20260828:293 | 20260828:356 | 20260829:46 | predicted_unverified |
| e2e_capture_00_01 | 678.044916 | 20260828:319 | 20260829:177 | 20260828:334 | predicted_unverified |
| station6_capture_02_0007 | 456.028139 | 20260828:371 | 20260829:78 | 20260828:372 | predicted_unverified |

数据读取既有运行数据目录`F:\EMR-Platform-local-review\runtime-phase2-8770\recognition\*/result.json`，按真实event_id和IQ完整路径关联候选，不按行号。结果、IQ路径、原始候选评分与来源在`artifacts/closed-set-20261130/real_cases.json`中保留。StationID是SQL目标标签，不等于独立确认的物理设备。

## 合成冻结结果复核

读取`F:\emitter_detection\outputs\identity_confidence_stage3\candidate_evidence_v3\frozen_test_predictions.csv`，仅选冻结方法`evidence_v3__beta`，1080条录波，包括已知360、库外720。

逐条用保存的Top-1/2/3身份生成闭集决策，并与原Top-1核对：**1080/1080排名保持一致，360条已知录波正确328条，即91.11%。**这只是取消拒识后的决策重放，没有重新运行冻结模型推理，不声称获得新的独立测试成绩。

720条库外设备也输出库内候选，不能因此声称身份正确。失败事实保留在`synthetic_closed_predictions.json/csv`，其中有truth_identity、known、correct和historical_accepted字段。未知真设备不在登记库的强制匹配不构成识别成功。

合成原路线的BPSK盲重建、登记代理匹配、LightGBM Ranker及候选支持模型保持原样；真实SQL路线没有改成合成sim_device识别。真实身份准确率仍not_evaluable。**91.11%不是实际竞赛成绩，也不是真实SQL StationID正确率。**

## UI与导出

03仅保留一个Top-1评价卡片，删除接受身份精确率以及其他辅助指标的展示。冻结指标仍来自`frozenIdentityEvaluation.json`及其SHA所指的既有实验文件，未修改该快照。

Top-1评估版本与真实事件版本分开选择。默认显示“暂无Top-1评估结果”；只有显式选择`identity_confidence_stage3/candidate_evidence_v3`才显示91.11%与328/360。切换事件版本清空评估选择，不把其他版本的91.11%自动套入当前事件。此处支持已有冻结评估版本，未自动推断任意导入包的评估数据。

中部展示实际Top-1 StationID、闭集模式、未验证状态、实测中心频率和并列提示；下部保留Top-3、SQL参考库、版本、原始IQ与来源。右侧算法路线更新为闭集输出，不再将unknown身份拒识描述为默认步骤。01、02算法与原业务源码均未修改。

CSV/JSON为模块内部`recognition-closed-set-v1`协议，标记“内部闭集识别结果”，不冒充官方提交格式。字段包含dataset_id、experiment_version、event_id、event_key、iq_file、reference_library、recognition_mode、predicted_top1_identity、top2_candidate、top3_candidate、prediction_status、identity_verification_status、result_source。JSON另保留审计排名，CSV保留兼容Top-3字段。浏览器导出的3300单事件CSV与JSON已实际下载校验，未写入单事件准确率。原01/02 CSV与完整源JSON下载保持原逻辑；原真实结果导入契约未改，内部闭集JSON不是原recognition-results-v1导入包。

## 测试与完整平台

- TypeScript现有与新增测试共28项通过：正常A02、极低分仍输出、库外B09被强制且错误、空库unavailable、无效数据、同分稳定、评估版本隔离及导出字段。
- Python第（3）项新增测试2项通过；正确命令为下方直接运行测试文件。首次以tests.test_closed_set_top1模块名执行失败，原因是tests并非可导入包；已改为直接文件执行，没有修改算法或降低断言。
- 三个真实案例Python/平台字段逐一一致；JSON/CSV浏览器下载校验通过。
- 完整`npm --prefix ui run build`通过，包含三个业务域的边界、类型检查；仍有既有chunk体积提示，无构建错误。
- 实际启动原Python平台，完整地址http://127.0.0.1:8770/。三个一级入口均显示并可切换，刷新后导航完整；01/02/03共享678事件不丢失，版本切换清空无关联评估，浏览器无新增error。
- 真实数据集仅有existing-real-iq，无第二个真实数据集可供跨数据集切换验收，未伪造数据集。现有导入契约由原测试覆盖，本轮未重导入或修改运行结果。
- 浏览器选择station_stage6时曾在异步加载尚未完成时点击超时；等待实际事件按钮后重新选择，确认456指定事件输出371。没有将默认选中事件370当成指定事件结果。

截图：`artifacts/closed-set-20261130/03-closed-top1.jpg`、`full-platform.jpg`和`456-closed-top1.jpg`。第一/第三阶段只检查原页面与空态，未运行其算法。

## 修改文件与冻结

平台修改仅在recognition：`identityResults.ts`、`components/IdentityAccuracy.vue`、`algorithmDescriptions.ts`、`styles.css`、`tests/accuracy.test.mjs`、新增`tests/closedSet.test.mjs`、README及本报告。原始冻结指标JSON未改，01/02工作台源码未改。

算法工程只新增属于第（3）项的`src/identification/closed_set_top1.py`与`tests/test_closed_set_top1.py`。没有修改任何原评分/特征提取/拒识函数、模型、历史输出或原始数据。新适配器可直接由第（3）项调用，旧开放集API仍为历史接口，未偷换其默认语义。

本轮开始前工作区干净且已备份。`protected_modules_hash_check.json`核对1703个受保护文件；预期仅新增授权闭集代码，其他受保护文件无改动。Git完整清单和diff --check结果在同目录；暂存区为空，不commit、不push、不改main。静态产物ui/dist是完整平台部署构建，不提交Git。

## 复现命令

```powershell
# 当前平台隔离工作区
npm --prefix ui run test:recognition
npm --prefix ui run build
$env:PYTHONPATH='F:/emitter_detection'
$env:PYTHONDONTWRITEBYTECODE='1'
& 'C:\Users\dell\.conda\envs\emitter_detection\python.exe' -X utf8 F:/emitter_detection/tests/test_closed_set_top1.py
& 'C:\Users\dell\.conda\envs\emitter_detection\python.exe' -X utf8 ui/src/modules/recognition/artifacts/closed-set-20261130/run_cases.py
node ui/src/modules/recognition/artifacts/closed-set-20261130/verify_actual.mjs
```

重放脚本只写本轮artifacts，不覆盖历史实验。决策重放改变的是是否输出身份，并未提高原排名能力；对真实数据仍需独立身份真值才能评价正确率。
