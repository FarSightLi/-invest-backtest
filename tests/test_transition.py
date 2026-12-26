"""场外基金 -> 场内 ETF 过渡引擎单测。"""

import unittest

import pandas as pd

from backtest.fund.engine import run_fund_buy_hold
from experiments.fund_etf_switch import run_fund_to_etf_transition


def _panel(periods=20):
    dates = pd.bdate_range("2026-01-01", periods=periods)
    idx = pd.DatetimeIndex(dates, name="date")
    df = pd.DataFrame(
        {
            "low_open": [100.0] * periods,
            "low_close": [100.0] * periods,
            "high_open": [200.0] * periods,
            "high_close": [200.0] * periods,
        },
        index=idx,
    )
    return df


class TransitionTests(unittest.TestCase):
    def _run(self, delay, x_extra=None):
        panel = _panel(20)
        idx = panel.index
        panel.loc[idx[11], ["low_open", "low_close"]] = [100.0, 110.0]  # T+1 日内 +10%
        panel.loc[idx[12], ["low_open", "low_close"]] = [110.0, 99.0]   # 次日 -10%
        panel.loc[idx[13], ["low_open", "low_close"]] = [99.0, 108.9]   # 再下日 +10%
        panel.loc[idx[14]:, ["low_open", "low_close"]] = 108.9
        panel.loc[idx[15], ["high_open", "high_close"]] = [200.0, 220.0]
        panel.loc[idx[16]:, ["high_open", "high_close"]] = 220.0
        nav = pd.Series(1.0, index=idx, name="adj_nav")
        info = {
            "buy_rate": 0.0,
            "redeem_tiers": [(0, 7, 0.015), (7, 100, 0.01), (100, float("inf"), 0.0)],
        }
        x = pd.Series(0.25, index=idx)
        x.iloc[10] = 0.15  # 首个 x<0.19 的 T 日
        if x_extra:
            for i, v in x_extra.items():
                x.iloc[i] = v
        cfg = {
            "initial_capital": 20000,
            "fees": {"commission_rate": 0.0, "min_commission": 0.0},
        }
        return run_fund_to_etf_transition(
            nav, info, panel, x, 0.19, 0.34, cfg, delay=delay
        )

    def test_delay_switches_entry_date_and_returns(self):
        # T=idx10，T+1 赎回=idx11；延迟 1/2/3 分别在 idx11/12/13 开盘买入
        res1 = self._run(1)
        res2 = self._run(2)
        res3 = self._run(3)

        self.assertEqual(res1.meta["trigger_date"], res1.nav.index[11])  # idx10 -> nav index +1
        self.assertEqual(res1.meta["redeem_date"], res1.nav.index[12])  # idx11
        self.assertEqual(res1.meta["etf_entry_date"], res1.nav.index[12])
        self.assertEqual(res2.meta["etf_entry_date"], res2.nav.index[13])
        self.assertEqual(res3.meta["etf_entry_date"], res3.nav.index[14])

        # 赎回费 1%（持有>7天）：
        # delay=1 经历 +10%/-10%/+10%，delay=2 经历 -10%/+10%，delay=3 只经历 +10%
        self.assertAlmostEqual(res1.nav.iloc[-1], 0.99 * 1.10 * 0.90 * 1.10, places=6)
        self.assertAlmostEqual(res2.nav.iloc[-1], 0.99 * 0.90 * 1.10, places=6)
        self.assertAlmostEqual(res3.nav.iloc[-1], 0.99 * 1.10, places=6)

        first1 = res1.trades.iloc[0]
        self.assertEqual((first1["from"], first1["to"]), ("fund", "low"))
        self.assertEqual(first1["signal_date"], res1.nav.index[11])
        self.assertAlmostEqual(float(first1["redeem_rate"]), 0.01)
        self.assertFalse(bool(first1["penalty_7d"]))
        self.assertEqual(list(res2.positions[11:14]), ["cash", "low", "low"])

    def test_etf_rotation_after_transition_uses_next_open(self):
        res = self._run(2, x_extra={14: 0.35})  # idx14 收盘 x>0.34
        # idx15 开盘由低侧切高侧，高侧当日 +10%
        self.assertEqual(len(res.trades), 2)
        second = res.trades.iloc[1]
        self.assertEqual((second["from"], second["to"]), ("low", "high"))
        self.assertEqual(second["date"], res.nav.index[16])  # idx15
        self.assertEqual(second["signal_date"], res.nav.index[15])  # idx14
        self.assertAlmostEqual(second["turnover"], 2.0)
        self.assertAlmostEqual(res.nav.iloc[-1], 0.99 * 0.90 * 1.10 * 1.10, places=6)

    def test_short_holding_penalty(self):
        res = self._run(1)
        # 手工构造持有仅 1 天的触发：T 在 idx0，T+1 赎回
        panel = _panel(10)
        idx = panel.index
        nav = pd.Series(1.0, index=idx, name="adj_nav")
        info = {
            "buy_rate": 0.0,
            "redeem_tiers": [(0, 7, 0.015), (7, float("inf"), 0.0)],
        }
        x = pd.Series(0.10, index=idx)
        cfg = {"initial_capital": 20000, "fees": {"commission_rate": 0.0, "min_commission": 0.0}}
        res_short = run_fund_to_etf_transition(
            nav, info, panel, x, 0.19, 0.34, cfg, delay=1
        )
        first = res_short.trades.iloc[0]
        self.assertTrue(bool(first["penalty_7d"]))
        self.assertAlmostEqual(float(first["redeem_rate"]), 0.015)
        self.assertAlmostEqual(res_short.nav.iloc[-1], 0.985, places=6)
        self.assertAlmostEqual(res.nav.iloc[-1], 0.99 * 1.10 * 0.90 * 1.10, places=6)


class BuyHoldTests(unittest.TestCase):
    def test_buy_hold_subscription_fee_and_ffill(self):
        panel = _panel(5)
        idx = panel.index
        nav = pd.Series([1.0, 1.1], index=idx[[0, 3]], name="adj_nav")
        info = {"buy_rate": 0.001, "redeem_tiers": [(0, 7, 0.015), (7, float("inf"), 0.0)]}
        res = run_fund_buy_hold(nav, info, idx)
        self.assertAlmostEqual(res.nav.iloc[0], 1.0)
        self.assertAlmostEqual(res.nav.iloc[1], 1.0 / 1.001)
        self.assertAlmostEqual(res.nav.iloc[-1], 1.1 / 1.001)

    def test_no_trigger_equals_buy_hold_minus_fee(self):
        panel = _panel(10)
        idx = panel.index
        nav = pd.Series(1.0, index=idx, name="adj_nav")
        info = {"buy_rate": 0.001, "redeem_tiers": [(0, 7, 0.015), (7, float("inf"), 0.0)]}
        x = pd.Series(0.25, index=idx)
        cfg = {"initial_capital": 20000, "fees": {"commission_rate": 0.0, "min_commission": 0.0}}
        res = run_fund_to_etf_transition(nav, info, panel, x, 0.19, 0.34, cfg, delay=1)
        self.assertEqual(len(res.trades), 0)
        self.assertAlmostEqual(res.nav.iloc[-1], 1.0 / 1.001)


if __name__ == "__main__":
    unittest.main()
