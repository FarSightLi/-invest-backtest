"""命令行入口：两套并列回测套件 etf / fund。

用法：
    python -m backtest etf run strategies/etf/cyb_dividend.yaml
    python -m backtest etf scan strategies/etf/cyb_dividend.yaml
    python -m backtest etf audit strategies/etf/cyb_dividend.yaml
    python -m backtest fund run strategies/fund/fund_signals_v2.yaml
    python -m backtest run ...   # 兼容旧用法，等同 etf run
"""

import argparse
import os
import sys


def _add_run_args(parser):
    parser.add_argument("config", help="策略 YAML 配置路径")
    parser.add_argument("--refresh", action="store_true", help="强制重新下载行情/净值数据")
    parser.add_argument("--html", dest="html", action="store_true", default=False,
                        help="生成 QuantStats HTML 报告（仅 ETF）")
    parser.add_argument("--no-html", dest="html", action="store_false", help=argparse.SUPPRESS)
    parser.add_argument("--output-dir", default=None, help="输出目录（默认 results/<name>）")


def _add_etf_subparsers(sub):
    run_p = sub.add_parser("run", help="运行单个场内 ETF 策略，输出标准回测结果")
    _add_run_args(run_p)

    scan_p = sub.add_parser("scan", help="按配置中的阈值网格批量回测场内 ETF 策略")
    scan_p.add_argument("config", help="策略 YAML 配置路径")
    scan_p.add_argument("--refresh", action="store_true", help="强制重新下载行情数据")
    scan_p.add_argument("--no-plots", action="store_true", help="不生成热力图")
    scan_p.add_argument("--output-dir", default=None, help="输出目录（默认 results/<name>）")

    audit_p = sub.add_parser("audit", help="对场内 ETF 策略做参数稳定性与统计检验")
    audit_p.add_argument("config", help="策略 YAML 配置路径")
    audit_p.add_argument("--refresh", action="store_true", help="强制重新下载行情数据")
    audit_p.add_argument("--output-dir", default=None, help="输出目录（默认 results/<name>）")


def _add_fund_subparsers(sub):
    run_p = sub.add_parser("run", help="按 YAML 批量回测场外基金信号，输出标准回测结果")
    run_p.add_argument("config", help="场外基金策略 YAML 配置路径")
    run_p.add_argument("--refresh", action="store_true", help="强制重新下载基金净值/费率")
    run_p.add_argument("--output-dir", default=None, help="输出目录（默认 results/<name>）")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m backtest",
        description="回测程序：场内 ETF 与场外基金两套并列回测套件（只输出原始回测结果）",
    )
    sub = parser.add_subparsers(dest="suite", required=True)

    etf_p = sub.add_parser("etf", help="场内 ETF 回测套件")
    etf_sub = etf_p.add_subparsers(dest="etf_command", required=True)
    _add_etf_subparsers(etf_sub)

    fund_p = sub.add_parser("fund", help="场外基金回测套件")
    fund_sub = fund_p.add_subparsers(dest="fund_command", required=True)
    _add_fund_subparsers(fund_sub)

    # 兼容旧 CLI：python -m backtest run/scan/audit 默认为 etf 套件
    _add_etf_subparsers(sub)

    args = parser.parse_args(argv)
    suite = args.suite
    if suite == "etf":
        action = args.etf_command
    elif suite == "fund":
        action = args.fund_command
    else:
        action = suite
        suite = "etf"

    try:
        if suite == "etf":
            if action == "run":
                from .etf.runner import run_command

                return run_command(
                    args.config,
                    refresh=args.refresh,
                    html=args.html,
                    output_dir=args.output_dir,
                )
            if action == "audit":
                from .etf.audit import audit_command

                return audit_command(
                    args.config,
                    refresh=args.refresh,
                    output_dir=args.output_dir,
                )
            from .etf.scan import scan_command

            return scan_command(
                args.config,
                refresh=args.refresh,
                no_plots=args.no_plots,
                output_dir=args.output_dir,
            )
        from .fund.runner import run_fund_command

        return run_fund_command(
            args.config,
            refresh=args.refresh,
            output_dir=args.output_dir,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 统一错误输出
        if os.environ.get("BACKTEST_DEBUG"):
            raise
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
