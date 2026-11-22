"""第二阶段运行配置与单位常量；输入锁定YAML快照，输出任务约束，不读观测。"""
from ..workbench.contracts import settings


def parameters() -> dict:
    """返回工程参数，Hz/m/ns单位由键名约定；依据stage2_plan第2节。"""
    return settings()['algorithm']['calculation']


def rules() -> dict:
    """返回固定比赛规则，门限不得运行时覆盖；依据规范2.2.1。"""
    return settings()['rules']


def nanoseconds_per_second() -> int:
    """返回秒至UTC纳秒的整数单位因子；不经浮点秒往返。
    依据：方案第8章；字段单位见docs/input_format.md。"""
    return settings()['algorithm']['native']['seconds_to_nanoseconds']
