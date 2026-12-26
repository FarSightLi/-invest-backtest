import unittest

import pandas as pd

from backtest.etf.engine import run_backtest
from backtest.etf.signals import desired_positions


def _panel(rows):
    dates = pd.bdate_range("2024-01-01", periods=len(rows))
    df = pd.DataFrame(rows, index=dates)
    return df


def _x(values, index):
    return pd.Series(values, index=index, name="x")


def _proportional_fees(rate):
    return {"commission_rate": rate, "min_commission": 0.0}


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

    def test_series_thresholds_and_nan_keep_position(self):
        idx = pd.bdate_range("2024-01-01", periods=5)
        x = pd.Series([0.15, 0.35, 0.35, 0.10, 0.10], index=idx)
        low = pd.Series([0.20, 0.20, float("nan"), 0.20, float("nan")], index=idx)
        high = pd.Series([0.30, 0.30, 0.30, 0.30, 0.30], index=idx)
        self.assertEqual(
            list(desired_positions(x, low, high, "cash")),
            ["low", "high", "high", "low", "low"],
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
            "initial_capital": 20000,
            "fees": _proportional_fees(0.001),
            "execution": {"price": "open", "lag": 1},
            "initial_position": "cash",
        }
        res = run_backtest(panel, x, 0.20, 0.30, cfg)

        # d1 买入扣 0.1%，低侧 +10%；d2 低侧 +10%；
        # d3 卖出扣 0.1%，再用剩余资金买入扣 0.1%，高侧日内 0%
        after_buy_1 = 20000 * (1 - 0.001)
        after_day_2 = after_buy_1 * 1.1 * 1.1
        after_sell = after_day_2 * (1 - 0.001)
        after_buy_2 = after_sell * (1 - 0.001)
        self.assertAlmostEqual(res.nav.loc[idx[0] - pd.Timedelta(days=1)], 1.0)
        self.assertAlmostEqual(res.nav.loc[idx[0]], 1.0)
        self.assertAlmostEqual(res.nav.loc[idx[1]], after_buy_1 * 1.1 / 20000)
        self.assertAlmostEqual(res.nav.loc[idx[2]], after_day_2 / 20000)
        self.assertAlmostEqual(res.nav.loc[idx[3]], after_buy_2 / 20000)

        trades = res.trades
        self.assertEqual(len(trades), 2)
        self.assertEqual(trades.iloc[0]["date"], idx[1])
        self.assertEqual(trades.iloc[0]["signal_date"], idx[0])
        self.assertEqual((trades.iloc[0]["from"], trades.iloc[0]["to"]), ("cash", "low"))
        self.assertAlmostEqual(trades.iloc[0]["turnover"], 1.0)
        self.assertAlmostEqual(trades.iloc[0]["cost_amount"], 20.0)
        self.assertAlmostEqual(trades.iloc[0]["cost_pct"], 0.001)
        self.assertEqual(trades.iloc[1]["date"], idx[3])
        self.assertEqual(trades.iloc[1]["signal_date"], idx[2])
        self.assertEqual((trades.iloc[1]["from"], trades.iloc[1]["to"]), ("low", "high"))
        self.assertAlmostEqual(trades.iloc[1]["turnover"], 2.0)
        self.assertAlmostEqual(trades.iloc[1]["cost_pct"], 0.001999)
        self.assertAlmostEqual(
            trades.iloc[1]["cost_amount"], after_day_2 - after_buy_2
        )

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
            "initial_capital": 20000,
            "fees": _proportional_fees(0.001),
            "execution": {"price": "close", "lag": 1},
            "initial_position": "low",
        }
        res = run_backtest(panel, x, 0.20, 0.30, cfg)

        # d0 净值 1；d1 旧持仓低侧 +20%，再卖出扣 0.1%、买入扣 0.1%；d2 高侧 +10%
        after_sell = 20000 * 1.2 * (1 - 0.001)
        after_buy = after_sell * (1 - 0.001)
        self.assertAlmostEqual(res.nav.loc[idx[0]], 1.0)
        self.assertAlmostEqual(res.nav.loc[idx[1]], after_buy / 20000)
        self.assertAlmostEqual(res.nav.loc[idx[2]], after_buy * 1.1 / 20000)
        self.assertAlmostEqual(res.nav.loc[idx[3]], after_buy * 1.1 / 20000)

        self.assertEqual(len(res.trades), 1)
        t = res.trades.iloc[0]
        self.assertEqual(t["date"], idx[1])
        self.assertEqual(t["signal_date"], idx[0])
        self.assertEqual((t["from"], t["to"]), ("low", "high"))
        self.assertAlmostEqual(t["turnover"], 2.0)
        self.assertAlmostEqual(t["cost_pct"], 0.001999)


class MinCommissionTests(unittest.TestCase):
    def _flat_panel(self):
        rows = {
            "low_open": [100.0, 100.0, 100.0, 100.0],
            "low_close": [100.0, 100.0, 100.0, 100.0],
            "high_open": [100.0, 100.0, 100.0, 100.0],
            "high_close": [100.0, 100.0, 100.0, 100.0],
        }
        panel = _panel(rows)
        x = _x([0.15, 0.35, 0.25, 0.25], panel.index)
        return panel, x

    def _cfg(self, capital):
        return {
            "initial_capital": capital,
            "fees": {"commission_rate": 0.0002354, "min_commission": 5.0},
            "execution": {"price": "open", "lag": 1},
            "initial_position": "cash",
        }

    def test_min_commission_charged_per_leg_at_20k_capital(self):
        panel, x = self._flat_panel()
        cfg = self._cfg(20000)
        res = run_backtest(panel, x, 0.20, 0.30, cfg)

        # 2 万时 2.354bps 佣金为 4.708 元 < 5 元，买卖每条腿都按 5 元收
        trades = res.trades
        self.assertEqual(len(trades), 2)
        self.assertAlmostEqual(trades.iloc[0]["cost_amount"], 5.0)
        self.assertAlmostEqual(trades.iloc[0]["cost_pct"], 5.0 / 20000)
        self.assertAlmostEqual(trades.iloc[1]["cost_amount"], 10.0)
        self.assertAlmostEqual(trades.iloc[1]["cost_pct"], 10.0 / 19995)
        self.assertAlmostEqual(res.nav.iloc[-1], 19985 / 20000)

    def test_rate_applies_when_capital_above_minimum_threshold(self):
        panel, x = self._flat_panel()
        capital = 1_000_000
        cfg = self._cfg(capital)
        res = run_backtest(panel, x, 0.20, 0.30, cfg)

        rate = 0.0002354
        first_fee = capital * rate
        after_first = capital - first_fee
        sell_fee = after_first * rate
        after_sell = after_first - sell_fee
        buy_fee = after_sell * rate
        after_buy = after_sell - buy_fee

        trades = res.trades
        self.assertAlmostEqual(trades.iloc[0]["cost_amount"], first_fee)
        self.assertAlmostEqual(trades.iloc[1]["cost_amount"], sell_fee + buy_fee)
        self.assertAlmostEqual(res.nav.iloc[-1], after_buy / capital)

    def test_initial_capital_changes_cost_pct(self):
        panel, x = self._flat_panel()
        small = run_backtest(panel, x, 0.20, 0.30, self._cfg(20000))
        large = run_backtest(panel, x, 0.20, 0.30, self._cfg(1_000_000))
        self.assertGreater(
            small.trades.iloc[0]["cost_pct"], large.trades.iloc[0]["cost_pct"]
        )


if __name__ == "__main__":
    unittest.main()
