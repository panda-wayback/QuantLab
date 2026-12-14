from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

DATASETS = ("stock_list", "daily_bars", "minute_bars", "adj_factors")


@dataclass(frozen=True)
class Capability:
    """能力声明的一项:插件对某个数据集能做什么。"""

    dataset: str
    freqs: tuple[int, ...] | None = None  # 只对 minute_bars:支持的周期,None 不限
    since: date | None = None  # 最早可取日期
    recent_days: int | None = None  # 只能取最近 N 天内的数据
    max_bars: int | None = None  # 单次请求最多返回的条数

    def span_days(self, freq: int | None = None) -> int | None:
        """由 max_bars 换算出的单次请求最长区间天数(保证区间内的条数不超过 max_bars)。"""
        if self.max_bars is None:
            return None
        if self.dataset == "daily_bars":
            return max(1, self.max_bars * 7 // 5)  # 每 7 个自然日至多 5 个交易日
        if self.dataset == "minute_bars" and freq:
            per_day = max(1, 240 // freq)  # 每个交易日的分钟 K 条数
            return max(1, self.max_bars // per_day)  # 每个自然日至多一个交易日
        return None

    def covers(self, dataset: str, params: dict, today: date) -> bool:
        if self.dataset != dataset:
            return False
        freq = params.get("freq")
        if self.freqs is not None and freq is not None and freq not in self.freqs:
            return False
        end = params.get("end")
        if self.since is not None and end is not None and end < self.since:
            return False
        start = params.get("start")
        if self.recent_days is not None and start is not None:
            if start < today - timedelta(days=self.recent_days):
                return False
        return True


@dataclass(frozen=True)
class Limits:
    """插件声明的节制参数默认值;settings 显式配置时以 settings 为准。"""

    request_interval: float = 1.0  # 相邻请求最小间隔(秒)
    request_jitter: float = 0.0  # 间隔之外再随机增加 0~jitter 秒
    retries: int = 2
    retry_wait: float = 5.0
    cooldown_minutes: int = 30  # 首次被拒绝后的冷却分钟数
    max_cooldown_minutes: int = 720  # 反复被拒绝时加倍冷却的上限
    per_minute: int | None = None  # 每分钟最多请求次数
    per_day: int | None = None  # 每天最多请求次数(北京时间自然日)
