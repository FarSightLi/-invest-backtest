"""场外基金二元信号与成交时序单测（合成行情）。"""

import unittest

import numpy as np
import pandas as pd

from backtest.fund.engine import run_fund_backtest
from backtest.fund.fees import redemption_rate
from backtest.fund.metrics import compute_fund_metrics
from backtest.fund.signals import compute_signal, signal_state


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
        self.assertEqual(list(res.positions), ["fund"] * 3 + ["cash"] * 3)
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

    def test_new_signal_definitions(self):
        rng = np.random.default_rng(7)
        nav = _nav(np.cumprod(1 + rng.normal(0.0005, 0.012, 300)))
        z, zb, zs, _ = compute_signal(nav, "zscore", N=60)
        self.assertEqual((zb, zs), (0.8, -0.8))
        self.assertAlmostEqual(z.iloc[-1], (nav.iloc[-1] - nav.iloc[-60:].mean()) / nav.iloc[-60:].std(ddof=1))
        sm, sb, ss, _ = compute_signal(nav, "sharpe_momentum", N=40)
        self.assertEqual((sb, ss), (0.3, -0.3))
        self.assertAlmostEqual(
            sm.iloc[-1],
            (nav.iloc[-1] / nav.iloc[-41] - 1) / nav.pct_change().iloc[-40:].std(ddof=1),
        )
        p, pb, ps, _ = compute_signal(nav, "rel_percentile", window=250)
        self.assertEqual((pb, ps), (0.8, 0.2))
        self.assertGreaterEqual((1 - p).dropna().min(), 0.0)
        self.assertLessEqual((1 - p).dropna().max(), 1.0)
        d, db, ds, _ = compute_signal(nav, "donchian", N_in=40, N_out=20)
        # 上轨/下轨均不含 T 日
        self.assertAlmostEqual((db - d + nav).iloc[-1], nav.shift(1).iloc[-40:].max())
        self.assertAlmostEqual(d.iloc[-1], nav.iloc[-1] - nav.shift(1).iloc[-20:].min())
        self.assertEqual(ds, 0.0)

    def test_dynamic_threshold_signal_state(self):
        x = pd.Series([1.0, 1.0, 2.0, 0.5, -1.0, -1.0], index=pd.RangeIndex(6))
        buy = pd.Series([1.5, 1.5, 1.5, 1.5, 1.5, 1.5])
        tgt, act = signal_state(x, buy, 0.0, initial="cash")
        self.assertEqual(list(tgt), ["cash", "cash", "fund", "fund", "cash", "cash"])
        self.assertEqual(list(act), ["hold", "hold", "buy", "hold", "sell", "sell"])

    def test_peer_rotation_engine(self):
        """S7 切红利基金：持有期间获取 peer 净值收益，双边申赎费按各自费率扣除。"""
        dates = pd.bdate_range("2026-01-01", periods=30)
        idx = pd.DatetimeIndex(dates, name="date")
        nav = pd.Series([1.0] * 30, index=idx)
        peer = pd.Series([2.0] * 30, index=idx)
        peer.iloc[10:] = 2.2  # 第 11 天 peer 涨 10%
        # 1-p: 第 5 天 0.9（p<0.2 持有本基金）；第 8 天 0.1（p>0.8 切 peer）；第 12 天 0.9（切回本基金）
        x = pd.Series([0.5] * 30, index=idx)
        x.iloc[5] = 0.9
        x.iloc[8] = 0.1
        x.iloc[12] = 0.9
        info = {"buy_rate": 0.001, "redeem_tiers": [(0, 7, 0.015), (7, np.inf, 0.0)]}
        peer_info = {"buy_rate": 0.0, "redeem_tiers": [(0, 7, 0.015), (7, np.inf, 0.0)]}
        res = run_fund_backtest(nav, x, 0.8, 0.2, info, cash_annual=0.0,
                                alt_nav=peer, alt_info=peer_info)
        self.assertEqual(res.positions.iloc[0], "fund")
        self.assertEqual(res.positions.iloc[9], "peer")  # idx=8 信号 -> idx=9 T+1 换仓
        self.assertEqual(list(res.trades["from"]), ["fund", "peer"])
        self.assertEqual(list(res.trades["to"]), ["peer", "fund"])
        self.assertAlmostEqual(res.nav.iloc[11], 1.10, places=6)  # 持有本基金 13 天免赎回费，T+2 起 peer 涨 10%
        self.assertAlmostEqual(float(res.trades.iloc[1]["buy_rate"]), 0.001, places=6)
        self.assertEqual(bool(res.trades.iloc[1]["penalty_7d"]), True)  # peer 持有 3 自然日，罚没 1.5%


if __name__ == "__main__":
    unittest.main()
