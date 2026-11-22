"""本子任务稳定计算入口；实现仍在本目录，不复制算法或改变数值规则。"""
from emr.calculation.occupancy import channel_definitions, integrate_channel, decide_frame, interval_summary, activity_events
__all__ = ['channel_definitions', 'integrate_channel', 'decide_frame', 'interval_summary', 'activity_events']
