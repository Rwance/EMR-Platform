"""项目唯一启动命令：python run_platform.py；具体生命周期归runtime/launcher.py。"""
from runtime import launcher

def __getattr__(name):
    """兼容现有管理脚本读取启动器工具函数，业务实现只在runtime中。"""
    return getattr(launcher,name)

if __name__=='__main__':
    launcher.entrypoint()
