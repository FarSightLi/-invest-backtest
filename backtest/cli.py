import argparse
import os
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m backtest",
        description="指数比值轮动策略回测（阈值状态机 + 参数扫描）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="运行单个策略配置，输出指标和报告")
    run_p.add_argument("config", help="策略 YAML 配置路径")
    run_p.add_argument("--refresh", action="store_true", help="强制重新下载行情数据")
    run_p.add_argument("--no-html", action="store_true", help="不生成 QuantStats HTML 报告")
    run_p.add_argument("--output-dir", default=None, help="输出目录（默认 results/<name>）")

    scan_p = sub.add_parser("scan", help="按配置中的阈值网格批量回测")
    scan_p.add_argument("config", help="策略 YAML 配置路径")
    scan_p.add_argument("--refresh", action="store_true", help="强制重新下载行情数据")
    scan_p.add_argument("--no-plots", action="store_true", help="不生成热力图")
    scan_p.add_argument("--output-dir", default=None, help="输出目录（默认 results/<name>）")

    audit_p = sub.add_parser("audit", help="对策略做参数稳定性、显著性与过拟合审计")
    audit_p.add_argument("config", help="策略 YAML 配置路径")
    audit_p.add_argument("--refresh", action="store_true", help="强制重新下载行情数据")
    audit_p.add_argument("--output-dir", default=None, help="输出目录（默认 results/<name>）")

    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            from .report import run_command

            return run_command(
                args.config,
                refresh=args.refresh,
                no_html=args.no_html,
                output_dir=args.output_dir,
            )
        if args.command == "audit":
            from .audit import audit_command

            return audit_command(
                args.config,
                refresh=args.refresh,
                output_dir=args.output_dir,
            )
        from .scan import scan_command

        return scan_command(
            args.config,
            refresh=args.refresh,
            no_plots=args.no_plots,
            output_dir=args.output_dir,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 统一错误输出
        if os.environ.get("BACKTEST_DEBUG"):
            raise
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
