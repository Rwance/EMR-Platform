# 运行层

唯一启动命令仍在项目根执行`python run_platform.py`。它转交launcher.py，管理FastAPI与唯一worker、日志、端口、构建检查及Ctrl+C停止。emr_runtime为服务装配和共享运行基础，workbench为可恢复运行控制。

子任务不得新建独立worker、队列、数据库或启动入口。开发后确认无活动任务再正常重启；不能直接结束所有Python进程。
