"""沪深300 估值/ERP 信号与基金 runner 单测（mock 数据，不联网）。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import yaml

from backtest.fund.runner import run_fund_command
from backtest.fund.signals import compute_valuation_signal


class ValuationSignalTests(unittest.TestCase):
    def test_pe_percentile_direction_and_thresholds(self):
        idx = pd.bdate_range("2026-01-01", periods=10)
        pe_up = pd.Series(np.arange(10, 20, dtype=float), index=idx)
        x, buy_above, sell_below, label = compute_valuation_signal(
            "pe_percentile", pe_up, window=5
        )
        self.assertEqual(buy_above, 0.75)
        self.assertEqual(sell_below, 0.25)
        self.assertIn("PE-TTM", label)
        self.assertTrue(np.isnan(x.iloc[3]))
        # 当前 PE 在近 5 日最高位 -> 便宜度 0 -> 卖出区
        self.assertAlmostEqual(x.iloc[4], 0.0)
        self.assertLess(x.iloc[4], sell_below)

        pe_down = pd.Series(np.arange(19, 9, -1, dtype=float), index=idx)
        x_down, _, _, _ = compute_valuation_signal(
            "pe_percentile", pe_down, window=5
        )
        # 当前 PE 在近 5 日最低位 -> 便宜度 0.8 -> 买入区
        self.assertAlmostEqual(x_down.iloc[4], 0.8)
        self.assertGreater(x_down.iloc[4], buy_above)

    def test_erp_percentile_uses_yield_in_percent(self):
        idx = pd.bdate_range("2026-01-01", periods=10)
        pe = pd.Series(10.0, index=idx)
        yield_pct = pd.Series(np.linspace(2.0, 1.0, 10), index=idx)
        x, buy_above, sell_below, label = compute_valuation_signal(
            "erp_percentile", pe, bond_yield=yield_pct, window=5
        )
        self.assertEqual((buy_above, sell_below), (0.8, 0.2))
        self.assertIn("ERP", label)
        self.assertTrue(np.isnan(x.iloc[3]))
        # 盈利收益率固定、国债收益率下行 -> ERP 处于窗口最高位
        self.assertAlmostEqual(x.iloc[4], 1.0)
        self.assertGreater(x.iloc[4], buy_above)


def _nav_frame(dates, values):
    return pd.DataFrame(
        {
            "unit_nav": values,
            "cum_nav": values,
            "dividend": 0.0,
            "adj_nav": values,
        },
        index=pd.DatetimeIndex(dates, name="date"),
    )


class ValuationRunnerTests(unittest.TestCase):
    def test_auto_start_peer_scope_and_coverage(self):
        dates = pd.bdate_range("2026-01-01", periods=30)
        values = 1.0 + 0.01 * np.sin(np.arange(30))
        fund_frame = _nav_frame(dates, values)
        peer_frame = _nav_frame(dates[15:], values[15:])
        pe_frame = pd.DataFrame(
            {"pe_ttm": np.linspace(10.0, 18.0, 30)}, index=dates
        )
        yield_frame = pd.DataFrame(
            {"yield_10y_pct": np.linspace(2.0, 1.5, 30)}, index=dates
        )
        info = {
            "code": "110020",
            "name": "测试沪深300联接",
            "fund_type": "指数型",
            "buy_rate": 0.0012,
            "buy_rate_raw": 0.012,
            "redeem_tiers": [(0, 7, 0.015), (7, float("inf"), 0.005)],
        }
        cfg = {
            "name": "valuation_runner_demo",
            "funds": ["110020"],
            "peer": "012761",
            "initial_position": "fund",
            "fees": {"cash_annual": 0.015, "subscription_discount": 0.1},
            "execution": {"lag": 1},
            "strategies": [
                {
                    "id": "S7",
                    "kind": "rel_percentile",
                    "label": "S7",
                    "params": {"window": 5},
                },
                {
                    "id": "S9",
                    "kind": "pe_percentile",
                    "label": "S9",
                    "params": {"window": 5},
                },
                {
                    "id": "S10",
                    "kind": "erp_percentile",
                    "label": "S10",
                    "params": {"window": 5},
                },
            ],
            "windows": [
                {"label": "全周期_信号有效起", "start": "auto", "end": None}
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "cfg.yaml"
            cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
            out = Path(tmp) / "out"

            def nav_loader(code, refresh=False):
                return peer_frame if code == "012761" else fund_frame

            with patch("backtest.fund.runner.load_fund_nav", side_effect=nav_loader), \
                 patch("backtest.fund.runner.load_fund_info", return_value=info), \
                 patch("backtest.fund.runner.load_csi300_pe", return_value=pe_frame), \
                 patch("backtest.fund.runner.load_cn_10y_yield", return_value=yield_frame):
                rc = run_fund_command(cfg_path, output_dir=out)

            self.assertEqual(rc, 0)
            runs = pd.read_csv(out / "runs.csv", dtype={"code": str})
            self.assertEqual(len(runs), 3)
            runs_by_id = {row["strategy_id"]: row for _, row in runs.iterrows()}
            # S9/S10 不受 peer 区间截断：从基金完整历史/PE 信号有效起点回测
            self.assertLess(runs_by_id["S9"]["start"], runs_by_id["S7"]["start"])
            self.assertLess(runs_by_id["S10"]["start"], runs_by_id["S7"]["start"])

            s7_cov = json.loads(
                (out / "runs" / "110020_S7_全周期_信号有效起" / "data_coverage.json").read_text(
                    encoding="utf-8"
                )
            )
            s9_cov = json.loads(
                (out / "runs" / "110020_S9_全周期_信号有效起" / "data_coverage.json").read_text(
                    encoding="utf-8"
                )
            )
            s10_cov = json.loads(
                (out / "runs" / "110020_S10_全周期_信号有效起" / "data_coverage.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertIn("peer", s7_cov)
            self.assertEqual(s7_cov["fund"]["start"], str(dates[15].date()))
            self.assertNotIn("csi300_pe_ttm", s7_cov)
            self.assertEqual(s9_cov["fund"]["start"], str(dates[0].date()))
            self.assertIn("csi300_pe_ttm", s9_cov)
            self.assertIn("cn_10y_yield", s10_cov)


if __name__ == "__main__":
    unittest.main()
