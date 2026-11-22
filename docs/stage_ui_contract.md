# 识别与预测独立页面契约（2026-11-21）

本次按用户新要求替代“共用历史主图、仅切工具”设计。第一阶段保留CalculationWorkbench/CalculationResults；识别归ui/src/modules/recognition和recognition；预测归ui/src/modules/prediction和prediction；运行调度仍归runtime。三个阶段不再共用同一种主图。切换第一/第三阶段保留occupancy/field/trajectory子任务，识别独立维护signal/parameters/accuracy，三识别页共享事件与筛选。

## 1 真实识别结果导入

目前没有找到XCiT/随机森林权重、推理程序或真实输出文件。本次不生成分类，不将SQL代码作为IQ预测。接口接收外部已运行模型的输出，并明确标注“外部导入，本平台未执行”。声明模型及版本用于追溯，不等于平台核实了外部推理的真实性。

- GET /api/recognition/results：数据集/实验版本索引。
- GET /api/recognition/results/schema：实际Pydantic JSON Schema。
- POST /api/recognition/results/import：multipart file，UTF-8 JSON，最大大小在recognition/ui_contract.json中。
- GET /api/recognition/results/{id}：版本、参考库、候选及评估口径。
- GET /api/recognition/results/{id}/events?offset=0&limit=1000：分页事件和total。UI读取全部分页，主表每页30条，分布图明确仅当前页；参考/候选表也分页。
- GET /api/recognition/results/{id}/download：原始外部结果JSON。

协议顶层字段：schema_version固定recognition-results-v1，dataset_id、experiment_version为必填非空字符串，events、references、candidates为数组，evaluation为可空对象。同dataset/version重复相同文件幂等复用，不同内容返回409，要求新版本。源文件和规范结果分别校验。原始IQ不复制。

events至少包含真实event_id、iq_file、start_ns、end_ns；时间为十进制UTC纳秒字符串，start<end。原event_id不改名；event_key为JSON编码的[dataset_id,experiment_version,event_id]，只用于跨版本隔离。其他字段缺失保持null，不生成默认物理量。

推荐事件字段与单位：

|类别|字段|
|---|---|
|原始证据|iq_file完整路径、xml_file或xml_path、receiver_model、receiver_serial、acquisition_time_ns、time_basis、start_sample、end_sample、source_result_file|
|时间/接收|start_ns、end_ns、sample_rate_hz、receiver_center_frequency_hz|
|IQ参数|measured_center_frequency_hz、bandwidth_3db_hz、bandwidth_3db_low_hz、bandwidth_3db_high_hz、bandwidth_99_percent_hz、detection_bandwidth_hz、amplitude_value、amplitude_unit、absolute_amplitude_calibration_state、calibration_provenance|
|质量|frequency_reliability、bandwidth_reliability、rf_out_of_bounds、possibly_mixed、parameter_window_truncated、quality_flags、boundary_state|
|分类|modulation、modulation_confidence、signal_type、signal_type_confidence、classification_state、modulation_model、signal_type_model、class_mapping_risk|
|参考|sql_reference_center_frequency_hz，仅在详情中单列，不代替实测RF|
|可选真实谱|spectrum.frequency_hz数组、spectrum.psd数组、spectrum.unit；无谱不绘图|

modulation非空预测（包括unknown）要求modulation_model.family=xcit及真实version；signal_type要求signal_type_model.family=random_forest及version。model对象可保留name、top_k、source_file等来源字段。not_inferred表示未推理，null表示无字段数据，unknown表示模型执行但未接受类别；界面不将三者互换。boundary_state推荐left_truncated/right_truncated/both_truncated/complete。quality_flags支持multiple_lobes、resolution_limited、possibly_mixed、rf_out_of_bounds、parameter_window_truncated、uncalibrated及保留的源标签。

幅值要求实际单位；normalized ADC RMS和dBFS不转换为dBm。绝对接收单位要求calibrated状态及详情校准依据。缺失3dB不以99%或检测框宽度补齐。前端时间用BigInt保留纳秒，Date只格式化整数秒；UTC/北京时间显示至少保留源微秒，精度不代表授时准确度。时间筛选支持UTC纳秒或带Z的ISO，非法输入提示且不应用该条件。

## 2 SQL参考、候选与精度

references字段：station_key（日期:StationID）、station_id、target_type（fixed/mobile）、reference_center_frequency_hz、working_frequencies_hz（正式频率集合）、reference_bandwidth_hz、bandwidth_definition、sql_signal_type_code/name、sql_modulation_code/name、start_ns/end_ns、label_quality、source_file。经纬度、position_semantics、reference_level/unit、template_association、manual_confirmation、snapshot_conflicts、physical_identity_validation在详情保留。多正式工作频率按数组表达；不从接收调谐偏差推断多频目标。

candidates引用本版本真实event_id；包含station_key、target_type、reference_frequency_hz、reference_bandwidth_hz、frequency_difference_hz、SQL代码、match_score、time_interpretation、time_compatible、spatial_evidence_state、recording_pattern_support、exact_event_pair_support、competing_station_ids、evidence_level、identity_state及source_file。平台不把分数叫准确率，不把cluster_id叫物理身份。

evaluation只有在外部声明independent_truth、truth_source_sha256、dataset_id、sample_scope、label_level、version、denominator、denominator_definition齐全且accuracy在[0,1]时才显示“导入评估准确率”；label_origin=sql_match拒绝用于本项准确率。没有这些依据时accuracy=null，显示“暂无独立身份真值，准确率不可计算”。当前生产库没有独立标签，所以未计算真实识别准确率。导入评估不表示本平台已重新计算或验证外部标签独立性。

## 3 预测模型与单worker

POST /api/prediction/tasks/{occupancy|field|trajectory}/validate-input接受parent_run_id及可选cutoff_ns，只要求本项已发布的第一阶段版本。场强截止考虑全部支撑观测可用时刻，占用截止来自真实有效判决，不以600秒名义窗口代替5秒观测；轨迹只读截止前的原分段。

POST同路径/runs需要明确model，不允许自动选择。支持的基线、阈值、时间单位及horizon配置在prediction/config.json；用户未选方法不提交。任务进入原SQLite runs表，task=prediction，由唯一worker在pipeline分派到prediction/jobs.py。API不执行模型。产物临时写入、校验、原子移动后发布，沿用Store.recover的校验恢复；失败明确failed，不覆盖父版本。

|子任务|实际基线|输入边界与输出限制|
|---|---|---|
|trajectory|last_segment_constant_velocity|每目标最后连续段最后两个不同时间点，实际Δt估计速度；超过配置间隔/太旧拒绝；保留二维，不编造U；误差=null；每分钟一点，连线仅视觉连接|
|occupancy|last_supported_minute_persistence|原有效判决按截止向前分钟窗裁剪，区间并集去重；以最后有效分钟的观测内占用率预测未来各分钟；保留低覆盖、噪声与原质量限制；不预测IQ/PSD|
|field|last_available_grid_persistence|每组频率/带宽/已有高度/极化/检波选最后可用网格；未来五时刻保持原数组与掩码，不生成新层；历史校准、外推和工程假设继续有效；数据年龄随未来时刻增长，不伪装为新测量|

基线用来提供可运行的透明参照，不代表已完成竞赛预测算法或实测未来精度验收。轨迹/场强无独立未来真值，误差为空；占用只有连续有效历史分钟才能做一步保持回测，报告样本分母，不当作独立未来测试。当前真实占用版本只有5秒有效观测，一分钟输入覆盖8.33%，没有可用相邻分钟回测，MAE=null；不能把原600秒覆盖0.83%与此混为一谈。

GET /api/prediction/results列版本，GET /results/{id}取锁定历史与未来结果；GET /results/{id}/grid?index=0按需校验并读一张网格；GET /results/{id}/download下载ZIP。result.json保留parent_run_id、parent_result_sha256、配置、构建、cutoff和源记录。ZIP含result.json、array_manifest.json及按sha256去重的arrays；URI通过原引用sha映射到包内数组，不复制IQ。ZIP逐成员回读，文件清单保存校验。UI另导出原精度CSV。

## 4 页面位置与验证边界

顶部三个阶段保持；识别域右侧入口固定信号识别、参数测量、识别精度。预测域固定占用率、场强、轨迹预测，不串用第一阶段的导航名称和主图。第一阶段工作台用KeepAlive保持，切换阶段不继续在隐藏区域重绘另一子任务的大图。预测三项各自保存父版本、模型、预测版本、分钟与选中对象；迟到响应校验工作区和run_id。

识别主表/分布、参数卡/实际谱、特征库/候选/评估三种布局不同。预测轨迹有历史/未来不同颜色线型、地理/等比例米制/已有真实U的三维点位视图、分钟回放、选点及可展开分时段表；占用是历史/未来占用率曲线；场强是原高度网格、原固定色标和有效掩码。未知空间高度的当前场图、二维轨迹不开放三维按钮。地图资源不可用时米制视图仍可使用。

测试在tests/test_stage_result_ui_contract.py和ui/tests/domainTime.test.cjs。真实生产资料浏览器检查在scripts/verify_stage_ui.py；所有正式预测均来源于现有真实第一阶段版本，识别无模型结果采用明确空态。本轮未导入仿真监测结果，未重新认证真实分类/预测精度，未证明外部模型性能。实际证据见data_active_real/reports/stage_ui_20261121。
