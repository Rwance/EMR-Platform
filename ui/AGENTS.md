# UI开发边界

本文件仅约束ui目录，用户本次已授权的结构迁移不需要额外确认。

- 三个业务域分别在src/modules/reconstruction、recognition、prediction开发；不要把业务代码放回src根或app。
- 业务域只导入本域和shared。跨阶段通过shared/contracts/platform.ts的版本引用与事件通信，不能引用兄弟域组件。
- 平台只能通过业务域index.ts、manifest.ts登记组件。日常页面开发不得改总App或登记表。
- 各域的API适配、标签词典、业务样式、状态和测试均归本域。外置样式必须限定本域根节点。
- shared只保留共同使用的显示/传输原语，不运行物理算法、评分或身份判定。不复制共享地图与坐标代码来绕过边界。
- 本域交付运行check:<domain>、test:<domain>、build:<domain>。公共改动运行test:shared、test:boundaries及完整build，并验证受影响页面。
- 生产启动仍为python run_platform.py。dev:<domain>只用于前端调试，不新增后端工作进程。
- 不引入仿真监测数据补画页面，不改变物理量、评分、校准、时间精度和质量含义。
