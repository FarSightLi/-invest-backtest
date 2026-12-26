import unittest

import numpy as np
import pandas as pd

from backtest.etf.audit import (
    _independent_nav,
    block_bootstrap,
    deflated_sharpe_ratio,
    pbo_cscv,
    probabilistic_sharpe_ratio,
)
from backtest.etf.engine import run_backtest


def _panel():
    dates = pd.bdate_range("2024-01-01", periods=40)
    rng = np.random.default_rng(7)
    low_close = 100.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.01, len(dates)))
    low_open = np.r_[low_close[0], low_close[:-1]] * (1.0 + rng.normal(0, 0.001, len(dates)))
    high_close = 100.0 * np.cumprod(1.0 + rng.normal(0.0, 0.006, len(dates)))
    high_open = np.r_[high_close[0], high_close[:-1]] * (1.0 + rng.normal(0, 0.001, len(dates)))
    return pd.DataFrame(
        {
            "low_open": low_open,
            "low_close": low_close,
            "high_open": high_open,
            "high_close": high_close,
        },
        index=dates,
    )


class AuditStatTests(unittest.TestCase):
    def test_psr_high_for_positive_returns(self):
        rng = np.random.default_rng(0)
        returns = 0.001 + rng.normal(0, 0.005, 1000)
        self.assertGreater(probabilistic_sharpe_ratio(returns, 0.0), 0.99)

    def test_dsr_penalizes_trial_variance(self):
        rng = np.random.default_rng(1)
        returns = 0.001 + rng.normal(0, 0.005, 1000)
        trials = rng.normal(0, 0.05, 117)
        dsr_small, sr0_small = deflated_sharpe_ratio(returns, trials * 0.1)
        dsr_large, sr0_large = deflated_sharpe_ratio(returns, trials)
        self.assertGreater(sr0_large, sr0_small)
        self.assertGreater(dsr_small, dsr_large)
        self.assertTrue(0.0 <= dsr_large <= 1.0)

    def test_pbo_low_for_uniquely_strong_strategy(self):
        rng = np.random.default_rng(1)
        matrix = rng.normal(0, 0.01, size=(800, 30))
        matrix[:, 0] = 0.003 + rng.normal(0, 0.001, size=800)
        result = pbo_cscv(pd.DataFrame(matrix), blocks=10)
        self.assertLess(result["pbo"], 0.1)

    def test_bootstrap_returns_reasonable_interval(self):
        rng = np.random.default_rng(2)
        returns = 0.001 + rng.normal(0, 0.01, 600)
        result = block_bootstrap(returns, block_size=20, n_boot=200, seed=3)
        low, high = result["sharpe_ci95"]
        self.assertLess(low, high)
        self.assertGreater(result["prob_sharpe_le_zero"], 0.0)


class IndependentReplicationTests(unittest.TestCase):
    def test_independent_nav_matches_engine_with_min_commission(self):
        panel = _panel()
        x = pd.Series(
            np.where(np.arange(len(panel)) % 12 < 6, 0.15, 0.40),
            index=panel.index,
        )
        cfg = {
            "initial_capital": 20000,
            "fees": {"commission_rate": 0.0002354, "min_commission": 5.0},
            "execution": {"price": "open", "lag": 1},
            "initial_position": "cash",
        }
        engine_res = run_backtest(panel, x, 0.20, 0.30, cfg)
        independent = _independent_nav(panel, x, 0.20, 0.30, cfg)
        self.assertLess((engine_res.nav - independent).abs().max(), 1e-9)

    def test_independent_nav_matches_engine_close_mode(self):
        panel = _panel()
        x = pd.Series(
            np.where(np.arange(len(panel)) % 10 < 5, 0.15, 0.40),
            index=panel.index,
        )
        cfg = {
            "initial_capital": 20000,
            "fees": {"commission_rate": 0.0002354, "min_commission": 5.0},
            "execution": {"price": "close", "lag": 1},
            "initial_position": "cash",
        }
        engine_res = run_backtest(panel, x, 0.20, 0.30, cfg)
        independent = _independent_nav(panel, x, 0.20, 0.30, cfg)
        self.assertLess((engine_res.nav - independent).abs().max(), 1e-9)


if __name__ == "__main__":
    unittest.main()
