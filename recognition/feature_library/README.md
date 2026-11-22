# 识别精度与特征库

本目录是独立开发边界。当前状态：implementation_required。

输入：版本化自建特征库；独立标签与组委会特征库（尚未提供附件1）。输出：SourceClassification；EvaluationReport。

不得修改其他子任务的算法或将未实现功能返回成功。复用runtime的单工作进程和data的原地读取；大数组只保存文件引用。每次提交需包含本目录实现、契约及tests中的对应数值/业务测试。
