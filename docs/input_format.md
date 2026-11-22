## 2026-11-12源2HAROGIC WAV场强接入

场强任务可直接选择原始*.part1.iq.wav，不需要XML；必须含已核对的prof/trig/data块和UID/原始时间文件名，普通双声道AUDIOREC WAV拒绝作为IQ。逐包GNSS和ScaleToV来自容器，物理PSD为mW/Hz，不再次除32768。field_target_band必须显式给出Hz上下边界，完整有效IF支撑后才积分。

新增业务选项：field_time_alignment取native（默认）或filename_engineering；field_height_policy取preserve_raw_strata（默认）或engineering_common_agl。后两个非默认值仅在field_calibration_mode=engineering且analysis_profile=diagnostic使用；比赛及真实校准禁止工程对齐。文件名工程时轴按Asia/Shanghai解释，DP保留条目相对偏移，Loc缺完整时刻时明确排除。空间高度未知仍null，共同假定1.5m AGL不是ENU层高。

run.source_adapter_configuration保存HAROGIC布局/缩放/时区及官方来源SHA快照。接收记录保留receiver_packet_evidence、physical_power_basis、原始/工程时标及time_alignment，规范化场强记录保留calibration_basis、height_fusion_assumption和质量位。完整示例与操作见field_data_deep_review_20261112.md。

# 独立子任务输入协议

## 2026-11-12区域场强新增契约

场强主模型为传播均值＋Matérn5/2残差GP。没有合格源先验时自动使用训练常数均值，不以轨迹生成作为前提。规范场强观测可提供`measurement_standard_uncertainty_db`（有限非负dB）；缺失采用明确记录的工程初值，非法负数不静默回退。接收值与位置、时间、Hz频带、高度基准、极化、检波、校准引用仍按下文规则。

可选`field_source_priors.json`为`record_kind=FieldSourcePrior`和`records`数组。每条必填`source_id`、`position_m`（本任务ENU米，维度与模型一致）、`coordinate_frame=ENU`、`coordinate_origin_lon_lat_alt`、`identity_evidence`、`position_evidence`、`position_uncertainty_m`、`valid_start_ns`、`valid_end_ns`、`frequency_low_hz`、`frequency_high_hz`。质量未解决、原点不一致、源位置超有效期或不确定度超配置上限的记录不作为先验。同源有效期重叠会显式失败，不能重复叠加。不能将RTK评分文件标成先验绕过来源隔离。

源参考场强`reference_field_dbv_per_m`及路径损耗指数`path_loss_exponent`可选。提供参考场强时需`propagation_parameter_evidence`。缺参考幅度时只允许单源用训练接收场拟合；多源不可辨识时明确失败。没有环境衰减资料时记录未建模，不虚构地形或建筑衰减。

任务选项`estimator`为`residual_gp`或`idw`。可选`field_target_band={frequency_low_hz,frequency_high_hz}`固定积分频带；规范SpectrumFrame需真实`frequency_edges_hz`、线性`psd_linear_per_hz`、`psd_unit=W/Hz或mW/Hz`、有效掩码及接收位置/位姿。覆盖不足或数字PSD无物理链时拒绝绝对场强计算。单独信号电平只能筛选已有相同频带，不能按目标带宽比例缩放。

新增`POST /api/compute/runs/{run_id}/field-points`请求为`{"slice_index":0,"positions_m":[[10,20]]}`，此处坐标仅示意。该接口从已发布模型查询，输出`values_dbv_per_m`、`latent_standard_deviation_db`、`observation_standard_deviation_db`、`state`、版本与时频高度定义。二维输入东/北，三维输入东/北/天。历史IDW版本无冻结GP模型时明确拒绝此接口，原网格仍可读取。

切片数组新增`state`（0无法计算、1测量位置后验、2测量支撑估计、3模型外推）、`measurement_supported_mask`、条件标准差及`model_*`训练/分解数组引用。新观测标准差所用通用噪声假设另有元数据定义。质量位和状态、条件标准差不能互相替代。导出ZIP包括冻结模型和校验和，不包括原始大IQ。

现行2026-11-08计算入口为/api/compute，三个任务分别导入。不需要public.json、共享catalog或人工审核。旧实验协议仍由历史模块保留，不能把旧dB数组当作新线性数组直接传入。方案第8章的显式dB频谱字段已通过schema_adapter兼容。

## 文件组织和约定

浏览器可选择任意盘符中的文件或文件夹；文件夹选择保留相对路径，普通多选只保留文件名。同名但内容不同的文件不得混入同一上传会话，请新建导入或保留文件夹层级。大文件可逐项选择服务端原件原地读取。只会引用/上传所选文件，不自动全盘搜索依赖。

JSON推荐结构：record_kind与records数组；也接受单条规范观测对象。CSV为UTF-8/UTF-8 BOM、逗号、首行字段名。JSON任意文件名只要record_kind明确即可；CSV可使用spectrum、field、locations、bearings、poses、event_sources主文件名，或逐行record_kind。未知名称/列结构明确返回UnsupportedInput，不猜字段含义。

时间字段time_ns、start_ns、end_ns为UTC纳秒十进制字符串，也可提供带时区ISO 8601（保留9位小数）；不得用浮点纳秒。入库int64，API仍为字符串。区间[start,end)，经纬度lon、lat顺序；平面坐标默认本任务约定的ENU米。任务选项origin_lon_lat_alt指定共同原点[经度度,纬度度,高度m]。缺原点仅采用计算显示原点，不作为官方基准确认。

质量位是可组合整数：MISSING=1，INVALID=2，UNCALIBRATED=4，TIME_UNCERTAIN=8，NOISE_UNVERIFIED=16，UNSUPPORTED=32，ESTIMATED=64，IDENTITY_UNCERTAIN=128，0为无已声明问题。不是概率。JSON禁止NaN/Infinity，缺失用null；派生.npy中无支撑为NaN并有mask，API序列化为null。

## 占用输入

### 已核对原生IQ/XML

同一导入中选择同逻辑目录、同主文件名的IQ和唯一XML。XML是采集元数据，不是背景信号。当前已核对Signal Hound Complex Short、小端int16交错I/Q，复样本4字节，文件长度必须等于4×SampleCount。XML需DataType、SampleRate、CenterFrequency、SampleCount、EpochNanos、IFBandwidth，SerialNumber用于接收机标识。

按400000复样本分帧，fs=40MHz时为10ms；Hann、段长min(8192,帧样本数)、50%段重叠、双边density Welch并fftshift。没有补零提高真实分辨率。单位为digital_amplitude_squared/Hz，未应用未经校准的ScaleFactor，不标dBm/Hz。EpochNanos按文件声明保留，不因文件名另加减8小时；跨设备绝对同步未因此得到证明。

SHR可读取真实扫描，但缺逐频点驻留/相容单位时不产生伪连续时间占用。普通双通道WAV、未知TXT IQ排列、TrackData不会因扩展名看似匹配就被当作可用IQ。

### 规范SpectrumFrame

|字段|类型/单位|要求|
|---|---|---|
|record_kind|字符串|SpectrumFrame，或由spectrum主文件名指定|
|observation_id / id|字符串|建议有；缺省用来源+行号生成不含源身份的标识|
|station_id|字符串|接收站，不能填未经确认的辐射源编号|
|time_ns,end_ns|ns字符串/带时区ISO|必填且end>time，是真实驻留支持区间|
|frequency_hz|number，Hz|建议提供中心频率；不是设备监测范围宽度|
|frequency_edges_hz|number[B+1]|递增频率单元边界|
|psd_linear_per_hz|number[B]|同单位线性PSD，不是dB|
|psd_unit|字符串|digital_amplitude_squared/Hz、W/Hz或mW/Hz|
|noise_linear_per_hz|number[B]|可选；与信号同支撑/单位/采集设置|
|noise_unit|字符串|提供时必须与psd_unit相同|
|valid_mask|boolean[B]|可选，false不参与分母|
|quality|integer|质量位组合|

大数组使用input_arrays，例如键psd_linear_per_hz对应对象{file:"psd.npy",row_index:0}。可用键只有frequency_edges_hz、psd_linear_per_hz、noise_linear_per_hz。file仅引用本次明确导入、相同逻辑相对目录的.npy；二维[帧,B]数组需row_index取一行，一维[B]可不填。边界也可为一维[B+1]。不得引用评分文件或导入外路径。单行读取受16MiB预算限制。

CSV里的数组/对象单元格使用合法JSON文本，并按CSV规则双引号转义。字段中不能存Python列表表达式或NaN。没有明确噪声参考时采用显式未验证估计，不阻断用户导入，也不代表可靠噪声标定；环境背景中已有发射不能自动作为纯噪声。

方案示意字段可使用frame_id、start、end、freq_edges_hz、psd、noise_psd、unit、valid_mask。unit明确为dBm/Hz时转mW/Hz，dBW/Hz转W/Hz，数字dB转数字线性PSD，再作同支撑积分。不同单位噪声拒绝。不要把字段psd与psd_linear_per_hz混为同一种编码。

占用输出含判决、时间统计、频点次数、区域可见性、时频面积、SignalEvent及源级统计。源级统计只接受event_sources文件的event_id/source_id/identity_basis，identity_basis为trusted_external或explicit_user_mapping。冲突映射保留冲突并不用于归源。事件ID需来自对应口径的已生成事件。站点占用率不能当源级正式成绩。

## 场强输入

|字段|类型/单位|要求|
|record_kind|字符串|FieldObservation，或field文件主名|
|observation_id,station_id|字符串|观测标识及采集站|
|time_ns|ns字符串/带时区ISO|采集时刻|
|frequency_hz,bandwidth_hz|number，Hz|有限正数，相同定义才融合|
|x_m,y_m 或 longitude_deg,latitude_deg|number|测量位置；ENU或WGS84|
|pose_id|字符串|移动站可引用本批StationPose，不使用当前最新位置代替采集位置|
|height_m,height_datum|number m / 字符串|测量高度层和基准|
|polarization,detector|字符串|明确极化/检波，不同定义不直接融合|
|value,unit|number / 字符串|dBV/m、V/m或有完整链条的dBuV/dBm|
|calibration_id|字符串|引用本批calibrations.json中的校准记录|
|quality|integer|无效、时钟不确定、未标定等不能作为有效场强|

calibrations.json用records数组，每项需calibration_id（或id），后台附校准文件来源及SHA。接收量换算还必须有antenna_factor_db_per_m、cable_loss_db、receiver_gain_db、impedance_ohm。dBuV换dBV/m为value+AF+L−G−120；dBm先按阻抗转电压。V/m转换用20log10。直接dBV/m/V/m也需可追溯校准来源，不能用随意命名的空校准声明证明真实现场精度。

校准记录可声明station_id、frequency_hz、bandwidth_hz、polarization、detector、frequency_low_hz/high_hz及valid_start_ns/end_ns；后台会检查已声明范围，频率和有效期为半开区间。invalid/expired/uncalibrated状态拒绝。未提供完整适用范围时只能按提供文件条件使用，不能称为校准认证。

场图默认1000m×1000m、10m网格；格心x_min+(i+0.5)×10、y_min+(j+0.5)×10，grid[j,i]。默认450m支持半径、0.5秒时间容差、0.1m高度容差是工程初值，待真实数据标定。默认从首观测所在分钟起点构建600秒切片，未落入容差的观测不用于该分钟瞬时场。

最多最近8点、p=2。重合测点直接返回；一般插值至少3点、非近共线、凸包内并满足半径。无支撑格返回null/mask，不填0；总场不自动分解到轨迹源。每格可查询测点ID、距离和采集时偏。

## 定位、测向和位姿

规范定位：record_kind=LocationFix或locations主文件名，必需time_ns、frequency_hz，以及x_m/y_m或WGS84经纬度。没有已确认源编号也可形成匿名候选历史。

可信身份以external_source_id和identity_basis声明，identity_basis为trusted_external/explicit_user_mapping。身份不确定质量位仍会保留候选。设备template_id不代表物理源。可提供position_covariance_m2二维对称正定矩阵及uncertainty_basis；未提供可靠依据时不启用滤波，也不发明定位误差半径。

规范测向：record_kind=BearingObservation，必需station_id、time_ns、frequency_hz、位置或pose_id、azimuth_deg、angle_frame。angle_frame为north_clockwise时正北0顺时针；platform_relative必须提供同站同采集时刻StationPose的heading_deg。内部角差wrap至[-π,π)。angle_error_std_deg有依据时可声明，默认权重不等于可信定位协方差。

StationPose：record_kind=StationPose，pose_id或observation_id/id，station_id、time_ns、位置、可选heading_deg。引用必须同站、时间差不超过配置容差、位姿质量有效。x/y明确ENU米；若声明coordinate_frame为其他系统必须先转换，不能将UTM直接当ENU。

原生Loc保留设备名义毫秒、候选身份和位置，不擅自做8小时时移；未确认绝对同步时只作同文件相对历史，不参与官方UTC精度评分。DP的布局及方位基准冲突仍是受限候选，TrackData无格式不解码。RTK默认独立参考，不作为重建输入，也不会仅因名称存在就自动评分。

## 独立评分参考

选择文件时可将唯一参考JSON标为“独立参考（仅评分）”，或在独立score_export命令中提供。参考不进入插值、定位、噪声或关联器。含reference或RTK的文件名也会保守隔离。校准/噪声数组不要使用评分参考文件名。

统一根字段task_kind=occupancy/field/trajectory、records数组。场强和轨迹还需origin_lon_lat_alt与输出完全一致，参考时间字段time_ns用UTC纳秒字符串。下列是字段约定，不是已经提供的实测真值：

- 占用records：source_id（正式源级）或station_id+frequency_low_hz/high_hz（站点诊断），channel_occupancy_ratio。源级默认要求600秒完整支持；观察支持口径诊断需明确metric_basis=observed_support。frequency_points：station_id、frequency_hz、occupancy_ratio。
- 场强records：time_ns、frequency_hz、grid_i、grid_j、reference_value_dbv_per_m。完整参考必须为预先指定5格×同一频率10个连续分钟起点共50点，无重复；缺失全保留分母。
- 轨迹records：source_id、time_ns、x_m、y_m。所有参考点进入分母，整轨一对一；默认只用精确时间戳，不跨段插值。显式最大插补间隔只作待确认适配配置，不能为了得分连长直线。

计分器保留原始信用与两位小数显示。占用原式(源信道信用和+频点M/N)/2也保留为未缩放值，但只有源级与完整窗口成立才给出；10分缩放和比赛总分矛盾仍待官方确认。软件通过、合成代数验证、真实精度、官方模板兼容四者分开。


## 比赛模式补充（2026-11-08）

占用/场强的比赛元数据使用task_definition.json。下载入口为/api/compute/competition-template；它只定义600秒任务和场强固定网格，不含观测或真值。空模板必须用实际任务信息填写并移除template_only标记。场强10m网格固定1km×1km，5个评分格在运行前确定。当前没有收到官方指定格及独立50点实测表，不能将任意示例格宣称为官方格。

源级占用需source_assignments.json（record_kind=SourceChannelAssignment）或明确事件—源证据。推荐前者：每行给出source_id、station_id、frequency_low_hz、高界frequency_high_hz、start_ns、end_ns、identity_basis、identity_evidence。时间范围是身份适用区间，不能把发射开关答案作为输入。观测以真实支持区间求并集，源级窗口占用率只有600秒有效支持及身份明确时才给值；短数据仍可查看有效观测内占用。归属带覆盖不足不能当作空闲。

calibration.json的真实记录需status=valid及evidence_description。接收电平换算需AF/L/G/阻抗和设备/频率/有效期；直接dBV/m观测仍需物理校准来源。measurement_definition包含高度、基准、极化、检波、clock_offset_ns、time_uncertainty_s、time_sync_evidence。Loc接收机先修正时钟，再检查窗口；规范FieldObservation.time_ns应已是校正UTC，不再次施加原始设备偏移。校准ID本身不是标定证书。

同位置的同设备观测先去重并选最接近目标时刻的观测。跨设备重合时，只有共同cross_calibration_group和各自正的measurement_standard_uncertainty_db才合并；否则保留差异并不作为该位置有效插值点。上述两项仅在需要合并重合设备时必需，不能自行填写工程数值冒充实测交叉校准。受限IDW至少3个非近共线独立位置、凸包内、固定支持半径；单个重合格仅代表该位置测量，不证明区域已重建。

基准JSON的完整字段及窗口/50点检查见docs/api_contract.md本次更新。参考文件在页面勾选为仅评分；校准、任务定义和源归属不是评分参考。原地选择G盘大文件后，可再选择本机小型元数据文件并点击导入，页面保留原件引用。


## 高度字段更新（2026-11-09）

输入FieldObservation/StationPose时分别保存：原设备altitude_m及altitude_datum/altitude_reference_point、天线离地高antenna_height_agl_m、必要地面高程ground_altitude_m/ground_altitude_datum，或直接测得的antenna_altitude_m。所有高度为m，必须附height_evidence。不能把设备高度与天线离地高直接相加，除非原高度明确就是地面高程。设备参考点到天线的竖向偏移使用antenna_offset_up_m。

统一计算坐标为WGS84椭球高定义原点的局部ENU，计算对象输出position_enu_m三元组，未知U保留null。正高输入须明确ORTHOMETRIC、垂直基准名称、大地水准面模型和N，按h=H+N转换；没有这些信息不猜用海拔作椭球高。已转换ENU输入提供x_m/y_m/z_m、coordinate_origin_lon_lat_alt（CSV用JSON数组）及coordinate_evidence。StationPose仍须按采集时间、设备及pose_id关联。

position_definition可放在已有calibration.json记录内，按同设备/有效期绑定；模板已更新。原始Loc设备高度0或10原样保留，不自动判为测得地面，也不从RTK目标轨迹移植高度。工程估计中的1.5m仅为工程假设离地高，不会生成空间z。

任务定义改用显式vertical_definition和逐格evaluation_cells对象，各自字段与取值方式见api_contract更新。界面“空间高度与5格评分位置”可填写同一结构，或导入task_definition.json。原点高度未知时预览只填写经纬度，不能自动补0；若选用数学参考椭球零高面，须明确标工程声明且不能据此认定接收机真实高度或官方区域。

每个评分格明确z_m和cell_center/ specified_point；后者另给格内x/y。后台在运行前冻结，固定50项导出保留各自坐标和缺失原因。没有数据支撑的高度层为空，不复制其它层。本次仍是逐层二维IDW，未实现层间三维体积推断。
