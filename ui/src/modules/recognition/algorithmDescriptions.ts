/** Read-only technical descriptions verified against current Python entrypoints. */
export const algorithmDescriptions = {
  signal: {
    title: '信号识别',
    name: 'STFT / CA-CFAR检测 · TorchSig XCiT调制分类 · 随机森林信号类型分类',
    flow: 'IQ + XML → STFT与自适应门限 → 连通区域与事件截取 → XCiT / 随机森林 → 事件CSV / JSON',
    role: '检测使用频域参考单元CA-CFAR与全局能量门限，闭运算后提取连通区域。截取IQ送入XCiT预训练模型判断调制，随机森林判断数字/模拟通信等信号类型。',
    input: '交织I/Q：小端int16或float32；XML提供采样率、接收频率与时间。解析为复数IQ。',
    output: '事件起止、调制类型、信号类型及边界/分类状态。',
    note: '本页读取已有结果，不在浏览器推理。survey版本未执行分类时保留not_inferred；XCiT权重与类别映射风险保留。YOLO仅部分流程作辅助，不是默认事件检测器。',
    sources: ['scripts/run_all.py', 'src/detection/cfar.py', 'src/classification/pretrained.py', 'src/classification/train.py'],
  },
  parameters: {
    title: '参数测量',
    name: 'Welch功率谱 · 相位差 / 扣噪谱质心 · 半功率交点 · ADC RMS',
    flow: '复数IQ片段 → Welch PSD与噪声扣除 → 中心频率 / 两侧−3dB交点 → RMS幅值与质量标志',
    role: '窄带使用相邻采样相位差，宽带使用扣噪谱质心，并叠加接收调谐及数字频移得到RF频率。3dB带宽取平滑PSD半功率包络两侧插值交点，不用检测框或99%占用带宽替代。',
    input: '保留测量尺度的复数IQ片段、当前采样率、接收中心频率及数字频移。',
    output: '中心频率Hz（界面MHz）、3dB带宽Hz（界面kHz）、normalized ADC RMS / dBFS及质量标志。',
    note: 'PSD峰值仅是辅助量；多谱瓣、分辨率受限、越界和截断单独标记。当前无绝对功率标定，ADC RMS / dBFS不等于dBm。默认保留原3dB估计，平滑实验支线不替换它。',
    sources: ['src/measurement/parameters.py', 'src/measurement/uncertainty.py', 'src/measurement/quality.py'],
  },
  accuracy: {
    title: '识别精度',
    name: '合成研究：BPSK盲重建 + 登记代理匹配 / LightGBM排序；真实IQ：SQL频率候选关联',
    flow: '合成IQ → BPSK盲重建 / LightGBM登记排序 → 候选支持模型 → 闭集Top-1设备ID；真实IQ特征 → SQL参考库检索 → 频差排序 → 闭集Top-1 StationID',
    role: 'BPSK盲重建估计符号节奏与组合压缩代理，按登记原型距离排序；其他适用场景使用LightGBM Ranker。两个LightGBM配对模型提供候选支持。闭集决策保留原排名，有效事件有候选即输出第一名，不经过unknown身份拒识。',
    input: '合成实验为复数IQ及独立设备登记库；真实路线为已有IQ实测参数与SQL固定/移动目标参考记录。',
    output: '合成输出sim_device设备ID；真实输出Top-1/2/3 StationID候选及未验证状态。328/360为拒识前已知录波的第一候选正确比例。',
    note: '91.11%属于独立合成测试，不是StationID真实准确率。真实候选按频差排序、同频保留竞争，第一名不代表身份确认。历史4维累积量/KNN/协方差相位仅作基线，不冒充当前方法。',
    sources: ['src/identification/bpsk_reconstruction_stage3.py', 'scripts/fuse_candidate_evidence_stage3.py', 'src/identification/competition_identity_stage3.py', 'src/identification/root_cause_sql.py'],
  },
} as const;

export function algorithmFor(task:string,version:string){
 if(version==='survey'&&task==='signal')return {...algorithmDescriptions.signal,
  name:'Welch谱峰调查 · 调制与信号类型未推理',
  flow:'IQ + XML → 非重叠调查窗口 → Welch谱峰搜索 → 候选事件索引',
  role:'survey版本保存调查窗谱峰候选，不是默认CFAR检测结果；该版本未执行XCiT或随机森林分类，保留not_inferred。',
  output:'谱峰候选坐标与调查窗口；调制/信号类型为not_inferred。',
  sources:['scripts/research_iq_identity.py']};
 if(version==='survey'&&task==='parameters')return {...algorithmDescriptions.parameters,
  name:'调查窗Welch谱峰定位 · 未执行完整参数测量',
  flow:'复数IQ调查窗口 → Welch谱峰 → 仅频率候选',
  role:'survey只保存谱峰频率候选，没有完整3dB带宽或幅值测量。缺失参数保留空值，不能用接收频率或检测框补填。',
  output:'频率候选及survey_peak_only质量标志；3dB带宽/幅值缺失。',
  sources:['scripts/research_iq_identity.py']};
 if(version==='station_stage6'&&task==='signal')return {...algorithmDescriptions.signal,
  flow:'IQ → STFT / CFAR → 分裂与脉冲种子 → 受保护边界扩展 → XCiT / 随机森林',
  role:'station_stage6在STFT检测上增加分裂、脉冲种子和受保护扩展。已处理事件使用XCiT与随机森林分类；未处理预算之外的事件保留原状态，不补造分类。',
  sources:['scripts/run_station_identification.py','src/detection/cfar.py','src/classification/pretrained.py']};
 return algorithmDescriptions[task as keyof typeof algorithmDescriptions]||algorithmDescriptions.signal;
}
