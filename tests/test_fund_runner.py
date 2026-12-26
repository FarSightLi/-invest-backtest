"""场外基金 YAML runner 与统一输出单测（mock 数据，不联网）。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import yaml

from backtest.common.result import TRADE_COLUMNS
from backtest.fund.fees import with_subscription_discount
from backtest.fund.runner import run_fund_command


def _nav_frame(values):
    dates = pd.bdate_range("2025-01-01", periods=len(values))
    idx = pd.DatetimeIndex(dates, name="date")
    return pd.DataFrame(
        {
            "unit_nav": values,
            "cum_nav": values,
            "dividend": 0.0,
            "adj_nav": values,
        },
        index=idx,
    )


class FundRunnerTests(unittest.TestCase):
    def test_fee_discount(self):
        info = {"buy_rate": 0.015, "buy_rate_raw": 0.015, "redeem_tiers": []}
        self.assertAlmostEqual(with_subscription_discount(info, None)["buy_rate"], 0.015)
        self.assertAlmostEqual(with_subscription_discount(info, 0.1)["buy_rate"], 0.0015)

    def test_runner_writes_per_run_contract_and_batch_summary(self):
        values = list(100.0 * np.cumprod(1.0 + 0.0005 * np.sin(np.arange(80))))
        frames = {"017960": _nav_frame(values), "012761": _nav_frame(values)}
        info = {
            "code": "017960",
            "name": "测试基金",
            "fund_type": "混合型",
            "buy_rate": 0.0015,
            "buy_rate_raw": 0.015,
            "redeem_tiers": [[0, 7, 0.015], [7, 30, 0.0075], [30, float("inf"), 0.0]],
        }
        cfg = {
            "name": "fund_runner_demo",
            "funds": ["017960", "012761"],
            "initial_position": "fund",
            "fees": {"cash_annual": 0.015, "subscription_discount": 0.1},
            "execution": {"lag": 1},
            "strategies": [
                {"id": "S1", "kind": "ma_dev", "label": "S1", "params": {"N": 20}},
            ],
            "windows": [{"label": "全周期", "start": None, "end": None}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "cfg.yaml"
            cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
            out = Path(tmp) / "out"
            with patch("backtest.fund.runner.load_fund_nav", side_effect=lambda code, refresh=False: frames[code]), \
                 patch("backtest.fund.runner.load_fund_info", return_value=info):
                rc = run_fund_command(cfg_path, output_dir=out)
            self.assertEqual(rc, 0)
            self.assertTrue((out / "runs.csv").exists())
            self.assertTrue((out / "latest_signals.csv").exists())
            self.assertTrue((out / "config.yaml").exists())
            runs = pd.read_csv(out / "runs.csv", dtype={"code": str})
            self.assertEqual(len(runs), 2)
            run_dirs = list((out / "runs").iterdir())
            self.assertEqual(len(run_dirs), 2)
            for run_dir in run_dirs:
                for name in (
                    "metrics.json",
                    "nav.csv",
                    "trades.csv",
                    "positions.csv",
                    "config.yaml",
                    "data_coverage.json",
                    "latest_signal.csv",
                ):
                    self.assertTrue((run_dir / name).exists(), f"{run_dir.name}/{name}")
                trades = pd.read_csv(run_dir / "trades.csv")
                for col in TRADE_COLUMNS:
                    self.assertIn(col, trades.columns)


if __name__ == "__main__":
    unittest.main()
