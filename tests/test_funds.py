"""场外基金二元信号与成交时序单测（合成行情）。"""

import unittest

import numpy as np
import pandas as pd

from backtest.funds import (
    compute_fund_metrics,
    compute_signal,
    redemption_rate,
    run_fund_backtest,
    signal_state,
)


def _nav(values, start="2026-01-01"):
    dates = pd.bdate_range(start, periods=len(values))
    return pd.Series(values, index=pd.DatetimeIndex(dates, name="date"), name="adj_nav")


class TestFundSignals(unittest.TestCase):
    def test_t_plus_1_execution_no_lookahead(self):
        """T 日收盘出卖出信号，T+1 当日仍享受基金涨跌，T+2 起才切现金。"""
        nav = _nav([1.0, 1.1, 0.8, 0.8, 0.8, 0.8])
        x = pd.Series([0.0, 0.0, -0.3, -0.3, -0.3, -0.3], index=nav.index)
        info = {"buy_rate": 0.0, "redeem_tiers": [(0, 7, 0.015), (7, np.inf, 0.0)]}
        res = run_fund_backtest(nav, x, 0.02, -0.02, info, cash_annual=0.0)
        # 第 3 天（idx=2, 0.8）收盘出信号，第 4 天（idx=3）收盘卖出：T+1 当日基金收益仍计入
        self.assertEqual(list(res.position), ["fund"] * 3 + ["cash"] * 3)
        self.assertAlmostEqual(res.nav.iloc[4], 0.8 * (1 - 0.015), places=6)
        self.assertEqual(len(res.trades), 1)
        self.assertEqual(res.trades.iloc[0]["signal_date"], nav.index[2])
        self.assertEqual(res.trades.iloc[0]["date"], nav.index[3])

    def test_penalty_and_cash_yield(self):
        """持有 <7 天赎回强制 1.5%，空仓按年化 1.5% 计息。"""
        self.assertEqual(redemption_rate(6, [(0, 7, 0.015), (7, np.inf, 0.0)]), 0.015)
        self.assertEqual(redemption_rate(7, [(0, 7, 0.015), (7, 30, 0.005), (30, np.inf, 0.0)]), 0.005)
        nav = _nav([1.0] * 40)
        x = pd.Series([0.0] * 40, index=nav.index)
        x.iloc[5] = -0.03  # 先清仓
        x.iloc[10] = 0.03  # 第 11 天买入信号 -> 第 12 天收盘买入
        x.iloc[14] = -0.03  # 第 15 天卖出信号 -> 第 16 天收盘卖出（持有 6 个自然日）
        info = {"buy_rate": 0.001, "redeem_tiers": [(0, 7, 0.015), (7, np.inf, 0.0)]}
        res = run_fund_backtest(nav, x, 0.02, -0.02, info, cash_annual=0.015)
        sell = res.trades[res.trades["from"] == "fund"].iloc[-1]
        self.assertTrue(bool(sell["penalty_7d"]))
        self.assertAlmostEqual(float(sell["redeem_rate"]), 0.015, places=6)
        rf = (1.015) ** (1 / 252) - 1
        self.assertAlmostEqual(res.nav.iloc[8] - 1.0, rf, places=9)

    def test_signal_state_bands(self):
        x = pd.Series([0.0, 0.03, 0.0, -0.03, 0.0], index=pd.RangeIndex(5))
        tgt, act = signal_state(x, 0.02, -0.02, initial="fund")
        self.assertEqual(list(tgt), ["fund", "fund", "fund", "cash", "cash"])
        self.assertEqual(list(act), ["hold", "buy", "hold", "sell", "hold"])

    def test_bond_circuit_signal(self):
        nav = _nav([1.0, 1.01, 1.02, 1.03, 1.025, 0.99, 0.995, 1.0, 1.005, 1.01, 1.015, 1.02])
        x, buy_above, sell_below, _, extra = compute_signal(
            nav, "bond_circuit", window=4, sell=-0.015
        )
        self.assertEqual(buy_above, -0.005)
        self.assertEqual(sell_below, -0.015)
        self.assertLess(x.iloc[7], -0.015)
        self.assertTrue(bool(extra.iloc[-1]))

    def test_metrics_win_rates(self):
        nav = _nav([1.0, 1.02, 1.01, 1.04])
        x = pd.Series([0.0, 0.03, 0.0, -0.03], index=nav.index)
        info = {"buy_rate": 0.0, "redeem_tiers": [(0, 7, 0.015), (7, np.inf, 0.0)]}
        res = run_fund_backtest(nav, x, 0.02, -0.02, info, cash_annual=0.0)
        m = compute_fund_metrics(res)
        self.assertGreater(m["total_return"], 0)
        self.assertGreaterEqual(m["daily_win_rate"], 0.0)
        self.assertLessEqual(m["daily_win_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
