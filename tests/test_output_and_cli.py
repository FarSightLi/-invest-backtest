"""统一输出契约与 CLI 路由单测。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import yaml

from backtest.cli import main
from backtest.common.output import flatten_run_row, write_run_output
from backtest.common.result import BacktestResult, TRADE_COLUMNS


class OutputContractTests(unittest.TestCase):
    def test_write_run_output_writes_standard_contract(self):
        idx = pd.bdate_range("2026-01-01", periods=3)
        nav = pd.Series(
            [1.0, 1.0, 1.01, 1.02],
            index=pd.DatetimeIndex([idx[0] - pd.Timedelta(days=1), *idx]),
            name="nav",
        )
        result = BacktestResult(
            nav=nav,
            returns=nav.pct_change().dropna(),
            positions=pd.Series(["cash", "fund", "fund"], index=idx, name="position"),
            trades=pd.DataFrame([{"date": idx[1], "from": "cash", "to": "fund", "cost_amount": 1.0}]),
            meta={"suite": "test"},
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = write_run_output(
                Path(tmp) / "run",
                result,
                {"total_return": 0.02},
                benchmarks={"buy_hold": {"total_return": 0.01}},
                config={"name": "demo"},
                coverage={"start": "2026-01-01"},
                latest_signal={"date": idx[-1], "x": 1.0},
                meta={"suite": "test", "name": "demo"},
            )
            for name in (
                "metrics.json",
                "nav.csv",
                "trades.csv",
                "positions.csv",
                "config.yaml",
                "data_coverage.json",
                "latest_signal.csv",
            ):
                self.assertTrue((out / name).exists(), name)
            payload = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["metrics"]["total_return"], 0.02)
            self.assertEqual(payload["meta"]["suite"], "test")
            trades = pd.read_csv(out / "trades.csv")
            for col in TRADE_COLUMNS:
                self.assertIn(col, trades.columns)
            nav_df = pd.read_csv(out / "nav.csv")
            self.assertIn("drawdown", nav_df.columns)
            self.assertIn("position", nav_df.columns)
            config = yaml.safe_load((out / "config.yaml").read_text(encoding="utf-8"))
            self.assertEqual(config["name"], "demo")

    def test_flatten_run_row_prefixes_benchmarks(self):
        row = flatten_run_row(
            {"suite": "fund", "params": {"N": 20}},
            {"cagr": 0.1},
            {"buy_hold": {"cagr": 0.08}},
        )
        self.assertEqual(row["suite"], "fund")
        self.assertEqual(row["params"], '{"N": 20}')
        self.assertAlmostEqual(row["benchmark_buy_hold_cagr"], 0.08)


class CliRoutingTests(unittest.TestCase):
    def test_etf_run_and_legacy_alias(self):
        with patch("backtest.etf.runner.run_command", return_value=0) as mocked:
            self.assertEqual(main(["etf", "run", "a.yaml", "--no-html"]), 0)
            self.assertEqual(mocked.call_args.args[0], "a.yaml")
            self.assertFalse(mocked.call_args.kwargs["html"])
            self.assertEqual(main(["run", "b.yaml"]), 0)
            self.assertEqual(mocked.call_args.args[0], "b.yaml")

    def test_fund_run_dispatch(self):
        with patch("backtest.fund.runner.run_fund_command", return_value=7) as mocked:
            rc = main(["fund", "run", "fund.yaml", "--output-dir", "/tmp/out"])
            self.assertEqual(rc, 7)
            self.assertEqual(mocked.call_args.args[0], "fund.yaml")
            self.assertEqual(mocked.call_args.kwargs["output_dir"], "/tmp/out")


if __name__ == "__main__":
    unittest.main()
