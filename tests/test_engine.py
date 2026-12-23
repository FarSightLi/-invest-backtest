import unittest

import numpy as np
import pandas as pd

from backtest.engine import run_backtest
from backtest.signals import desired_positions


def _panel(rows):
    dates = pd.bdate_range("2024-01-01", periods=len(rows))
    df = pd.DataFrame(rows, index=dates)
    return df


def _x(values, index):
    return pd.Series(values, index=index, name="x")


class SignalTests(unittest.TestCase):
    def test_state_persists_in_middle_band(self):
        idx = pd.bdate_range("2024-01-01", periods=5)
        x = pd.Series([0.15, 0.25, 0.35, 0.25, 0.10], index=idx)
        got = list(desired_positions(x, 0.20, 0.30, "cash"))
        self.assertEqual(got, ["low", "low", "high", "high", "low"])

    def test_initial_position_used_until_first_signal(self):
        idx = pd.bdate_range("2024-01-01", periods=3)
        x = pd.Series([0.25, 0.25, 0.35], index=idx)
        self.assertEqual(
            list(desired_positions(x, 0.20, 0.30, "low")),
            ["low", "low", "high"],
        )
        self.assertEqual(
            list(desired_positions(x, 0.20, 0.30, "cash")),
            ["cash", "cash", "high"],
        )


class EngineOpenTests(unittest.TestCase):
    def test_next_open_execution_costs_and_returns(self):
        rows = {
            "low_open": [100.0, 100.0, 110.0, 121.0],
            "low_close": [100.0, 110.0, 121.0, 121.0],
            "high_open": [100.0, 100.0, 100.0, 100.0],
            "high_close": [100.0, 100.0, 100.0, 100.0],
        }
        panel = _panel(rows)
        idx = panel.index
        # d0 收盘 x<low 发信号 -> d1 开盘买低侧；d2 收盘 x>high -> d3 开盘换高侧
        x = _x([0.15, 0.25, 0.35, 0.25], idx)
        cfg = {
            "execution": {"price": "open", "lag": 1, "cost_bps": 10},
            "initial_position": "cash",
        }
        res = run_backtest(panel, x, 0.20, 0.30, cfg)

        # 期望净值（基线 1，d0 空仓不动，d1 扣 10bps 后吃低侧 +10%，d2 低侧再 +10%，
        # d3 先低侧隔夜 121/121=1，再换高侧扣 2*10bps，高侧日内 0%）
        self.assertAlmostEqual(res.nav.loc[idx[0] - pd.Timedelta(days=1)], 1.0)
        self.assertAlmostEqual(res.nav.loc[idx[0]], 1.0)
        self.assertAlmostEqual(res.nav.loc[idx[1]], 0.999 * 1.1)
        self.assertAlmostEqual(res.nav.loc[idx[2]], 0.999 * 1.1 * 1.1)
        expected_d3 = 0.999 * 1.1 * 1.1 * 0.998
        self.assertAlmostEqual(res.nav.loc[idx[3]], expected_d3)

        trades = res.trades
        self.assertEqual(len(trades), 2)
        self.assertEqual(trades.iloc[0]["date"], idx[1])
        self.assertEqual(trades.iloc[0]["signal_date"], idx[0])
        self.assertEqual((trades.iloc[0]["from"], trades.iloc[0]["to"]), ("cash", "low"))
        self.assertAlmostEqual(trades.iloc[0]["turnover"], 1.0)
        self.assertAlmostEqual(trades.iloc[0]["cost_pct"], 0.001)
        self.assertEqual(trades.iloc[1]["date"], idx[3])
        self.assertEqual(trades.iloc[1]["signal_date"], idx[2])
        self.assertEqual((trades.iloc[1]["from"], trades.iloc[1]["to"]), ("low", "high"))
        self.assertAlmostEqual(trades.iloc[1]["turnover"], 2.0)
        self.assertAlmostEqual(trades.iloc[1]["cost_pct"], 0.002)

        self.assertEqual(
            list(res.positions),
            ["cash", "low", "low", "high"],
        )


class EngineCloseTests(unittest.TestCase):
    def test_next_close_execution_earns_old_holding_until_close(self):
        rows = {
            "low_open": [100.0, 100.0, 100.0, 100.0],
            "low_close": [100.0, 120.0, 132.0, 132.0],
            "high_open": [100.0, 100.0, 100.0, 100.0],
            "high_close": [100.0, 100.0, 110.0, 110.0],
        }
        panel = _panel(rows)
        idx = panel.index
        # d0 收盘 x>high，初始低侧；lag=1 close 表示 d1 收盘才换高侧
        x = _x([0.35, 0.25, 0.25, 0.25], idx)
        cfg = {
            "execution": {"price": "close", "lag": 1, "cost_bps": 10},
            "initial_position": "low",
        }
        res = run_backtest(panel, x, 0.20, 0.30, cfg)

        # d0 净值 1；d1 旧持仓低侧 +20%，再换仓扣 2*10bps；d2 高侧 +10%；d3 持平
        self.assertAlmostEqual(res.nav.loc[idx[0]], 1.0)
        self.assertAlmostEqual(res.nav.loc[idx[1]], 1.2 * 0.998)
        self.assertAlmostEqual(res.nav.loc[idx[2]], 1.2 * 0.998 * 1.1)
        self.assertAlmostEqual(res.nav.loc[idx[3]], 1.2 * 0.998 * 1.1)

        self.assertEqual(len(res.trades), 1)
        t = res.trades.iloc[0]
        self.assertEqual(t["date"], idx[1])
        self.assertEqual(t["signal_date"], idx[0])
        self.assertEqual((t["from"], t["to"]), ("low", "high"))
        self.assertAlmostEqual(t["cost_pct"], 0.002)


if __name__ == "__main__":
    unittest.main()
