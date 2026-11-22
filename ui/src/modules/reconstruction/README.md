# 电磁态势融合重建 UI

本目录由本任务开发者独立维护。公开入口index.ts/Module.vue，登记信息manifest.ts，页面在components，接口适配api.ts，测试在tests。

允许依赖本目录和../../shared；禁止引用兄弟任务或../../app内部实现。业务状态留在本域；跨阶段只发送shared/contracts/platform.ts定义的引用与事件。样式使用.reconstruction-workspace限定作用范围。

项目根目录命令：

- npm --prefix ui run dev:reconstruction
- npm --prefix ui run check:reconstruction
- npm --prefix ui run test:reconstruction
- npm --prefix ui run build:reconstruction

开发端口及协作、公共层维护方法见ui/README.md。常规业务页面修改不需要编辑App.vue、总登记表或其他任务目录。
