#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回测模块 — backtest.py
=======================
对黄金选股策略进行历史滚动回测，评估策略在不同参数下的表现。

用法：
    from backtest import run_backtest

    results = run_backtest(start_year=2020, end_year=2024)
    # 或自定义参数：
    results = run_backtest(2020, 2024, params={"roe_min": 12}, top_n=10)

    也可以直接运行：
    python backtest.py

依赖：
    golden_screener, akshare, pandas, numpy
"""

import sys
import os
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple, Any

import pandas as pd
import numpy as np

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from golden_screener import run_screen, DEFAULT_PARAMS, _safe_fetch


# ============================================================================
# 工具函数
# ============================================================================
def _get_price_on_date(symbol: str, target_date: str, window_days: int = 30) -> Optional[float]:
    """
    获取某只股票在指定日期附近的收盘价（前复权）。

    Args:
        symbol:      6位股票代码
        target_date: 目标日期 "YYYYMMDD"
        window_days: 向前搜索的天数窗口

    Returns:
        收盘价 或 None
    """
    import akshare as ak
    target_dt = datetime.strptime(target_date, "%Y%m%d")
    start_dt = target_dt - timedelta(days=window_days)
    start_str = start_dt.strftime("%Y%m%d")
    end_str = (target_dt + timedelta(days=5)).strftime("%Y%m%d")

    for attempt in range(2):
        try:
            df = ak.stock_zh_a_hist(
                symbol=symbol, period="daily",
                start_date=start_str, end_date=end_str, adjust="qfq"
            )
            if df is not None and len(df) > 0:
                # 统一列名
                date_col = None
                close_col = None
                for c in df.columns:
                    cs = str(c).lower()
                    if "date" in cs or "日期" in cs:
                        date_col = c
                    if "close" in cs or "收盘" in cs:
                        close_col = c
                if date_col and close_col:
                    df[date_col] = pd.to_datetime(df[date_col])
                    # 取不晚于目标日期的最近一个交易日
                    mask = df[date_col] <= target_dt
                    if mask.any():
                        row = df[mask].iloc[-1]
                        return float(row[close_col])
            break
        except Exception:
            if attempt == 0:
                time.sleep(1)
    return None


def _get_benchmark_returns(start_date: str, end_date: str) -> float:
    """
    获取沪深300指数在区间内的收益率。

    Args:
        start_date, end_date: "YYYYMMDD"
    """
    import akshare as ak
    try:
        df = ak.stock_zh_index_daily(symbol="sh000300")
        if df is None or len(df) == 0:
            return np.nan
        date_col = None
        close_col = None
        for c in df.columns:
            cs = str(c).lower()
            if "date" in cs or "日期" in cs:
                date_col = c
            if "close" in cs or "收盘" in cs:
                close_col = c
        if date_col and close_col:
            df[date_col] = pd.to_datetime(df[date_col])
            df = df.sort_values(date_col)
            start_dt = datetime.strptime(start_date, "%Y%m%d")
            end_dt = datetime.strptime(end_date, "%Y%m%d")
            mask_start = df[date_col] >= start_dt
            mask_end = df[date_col] <= end_dt
            if mask_start.any() and mask_end.any():
                p_start = float(df[mask_start].iloc[0][close_col])
                p_end = float(df[mask_end].iloc[-1][close_col])
                if p_start > 0:
                    return (p_end - p_start) / p_start
    except Exception:
        pass
    return np.nan


# ============================================================================
# 主回测函数
# ============================================================================
def run_backtest(
    start_year: int = 2019,
    end_year: int = 2024,
    params: Optional[Dict] = None,
    top_n: int = 10,
    verbose: bool = True,
) -> Dict[str, Any]:
    """
    对黄金选股策略进行年度滚动回测。

    流程：
        1. 对每个年份，用该年年报数据运行选股
        2. 取 ROE 降序前 top_n 只构建等权组合
        3. 假设在次年1月初买入，第三年1月初卖出
        4. 计算每期组合收益率
        5. 汇总统计

    Args:
        start_year:  回测起始年份（含），如 2019 表示用 2019 年报选股
        end_year:    回测结束年份（含），如 2024 表示用 2024 年报选股
        params:      选股参数，格式同 run_screen(params)
        top_n:       每期选入组合的股票数量
        verbose:     是否打印进度

    Returns:
        {
            "periods": [
                {
                    "year": 2020,
                    "buy_date": "2021-01-04",
                    "sell_date": "2022-01-04",
                    "candidates": ["000651", "600519", ...],
                    "returns": [0.15, 0.08, ...],  # 每只股票的收益率
                    "portfolio_return": 0.12,       # 等权组合收益
                    "benchmark_return": 0.05,       # 基准（沪深300）收益
                    "excess_return": 0.07,          # 超额收益
                    "candidate_count": 37,           # 选股数量
                },
            ],
            "summary": {
                "total_periods": 5,
                "annual_return": 0.15,
                "win_rate": 0.80,
                "max_drawdown": -0.20,
                "sharpe_ratio": 1.2,
                "total_return": 1.01,
                "benchmark_total_return": 0.60,
            },
        }
    """
    periods = []
    annual_returns = []

    if verbose:
        print("=" * 70)
        print("黄金选股 — 历史回测")
        print(f"回测区间: {start_year}–{end_year} 年报 | Top {top_n} 等权")
        print("=" * 70)

    for year in range(start_year, end_year + 1):
        if verbose:
            print(f"\n{'─' * 60}")
            print(f"[{year}] 年报选股...")

        # 1. 选股
        try:
            candidates = run_screen(params=params, as_of_year=year)
        except Exception as e:
            if verbose:
                print(f"  选股失败: {e}")
            continue

        if not candidates:
            if verbose:
                print(f"  无候选股票，跳过")
            continue

        # 取 top N（按 ROE 降序，已在 run_screen 中排序）
        top_stocks = candidates[:top_n]
        symbols = [s["symbol"] for s in top_stocks]
        if verbose:
            print(f"  候选 {len(candidates)} 只 → 取 Top {len(symbols)}")

        # 2. 计算后续收益
        buy_date = f"{year + 1}0104"   # 次年1月初
        sell_date = f"{year + 2}0104"  # 第三年1月初

        if verbose:
            print(f"  获取价格 {buy_date} → {sell_date} ...")

        stock_returns = []
        failed = 0
        for sym in symbols:
            buy_price = _get_price_on_date(sym, buy_date)
            sell_price = _get_price_on_date(sym, sell_date)
            if buy_price and sell_price and buy_price > 0:
                ret = (sell_price - buy_price) / buy_price
                stock_returns.append(ret)
            else:
                failed += 1
                stock_returns.append(np.nan)

        valid_returns = [r for r in stock_returns if not np.isnan(r)]
        if not valid_returns:
            if verbose:
                print(f"  全部无价格数据，跳过")
            continue

        portfolio_return = np.mean(valid_returns)

        # 基准收益
        benchmark_return = _get_benchmark_returns(buy_date, sell_date)

        period = {
            "year": year,
            "buy_date": buy_date,
            "sell_date": sell_date,
            "candidates": symbols,
            "returns": stock_returns,
            "portfolio_return": round(portfolio_return, 4),
            "benchmark_return": round(benchmark_return, 4) if not np.isnan(benchmark_return) else None,
            "excess_return": round(portfolio_return - benchmark_return, 4) if not np.isnan(benchmark_return) else None,
            "candidate_count": len(candidates),
            "valid_stocks": len(valid_returns),
            "failed_stocks": failed,
        }
        periods.append(period)
        annual_returns.append(portfolio_return)

        if verbose:
            excess_str = f"(超额 {period['excess_return']:+.1%})" if period["excess_return"] is not None else ""
            print(f"  组合收益: {portfolio_return:+.1%}  基准: {benchmark_return:+.1%}  {excess_str}")
            print(f"  个股权重: {len(valid_returns)} 只, 失败 {failed} 只")

    # 3. 汇总统计
    if not periods:
        return {"periods": [], "summary": {"total_periods": 0}}

    returns_arr = np.array(annual_returns)
    cumulative = np.prod(1 + returns_arr) - 1

    # 年化收益
    years_count = len(returns_arr)
    annual_return = (1 + cumulative) ** (1 / max(years_count, 1)) - 1

    # 胜率
    win_rate = np.sum(returns_arr > 0) / len(returns_arr)

    # 最大回撤
    cumulative_curve = np.cumprod(1 + returns_arr)
    peak = np.maximum.accumulate(cumulative_curve)
    drawdowns = (cumulative_curve - peak) / peak
    max_drawdown = float(np.min(drawdowns))

    # 夏普比率
    excess_returns = returns_arr - 0.02  # 无风险利率 ≈ 2%
    sharpe = np.mean(excess_returns) / np.std(excess_returns) * np.sqrt(1) if np.std(excess_returns) > 0 else 0

    # 基准累计收益
    bench_returns = [p["benchmark_return"] for p in periods if p["benchmark_return"] is not None]
    bench_cumulative = np.prod(1 + np.array(bench_returns)) - 1 if bench_returns else None

    summary = {
        "total_periods": len(periods),
        "annual_return": round(annual_return, 4),
        "total_return": round(cumulative, 4),
        "win_rate": round(win_rate, 4),
        "max_drawdown": round(max_drawdown, 4),
        "sharpe_ratio": round(sharpe, 4),
        "benchmark_total_return": round(bench_cumulative, 4) if bench_cumulative is not None else None,
        "avg_candidates_per_year": round(np.mean([p["candidate_count"] for p in periods]), 1),
    }

    result = {"periods": periods, "summary": summary}

    if verbose:
        _print_summary(result)

    return result


def _print_summary(result: Dict[str, Any]):
    """打印回测汇总报告"""
    s = result["summary"]
    print(f"\n{'=' * 70}")
    print("回测汇总")
    print(f"{'=' * 70}")
    print(f"回测期数:   {s['total_periods']}")
    print(f"累计收益:   {s['total_return']:+.1%}")
    print(f"年化收益:   {s['annual_return']:+.1%}")
    print(f"胜率:       {s['win_rate']:.0%}")
    print(f"最大回撤:   {s['max_drawdown']:.1%}")
    print(f"夏普比率:   {s['sharpe_ratio']:.2f}")
    if s["benchmark_total_return"] is not None:
        print(f"基准累计:   {s['benchmark_total_return']:+.1%} (沪深300)")
        excess = s["total_return"] - s["benchmark_total_return"]
        print(f"超额收益:   {excess:+.1%}")
    print(f"年均候选:   {s['avg_candidates_per_year']} 只")
    print(f"{'=' * 70}")

    # 年度明细表
    print(f"\n{'年份':<6} {'候选':<6} {'组合收益':<10} {'基准':<10} {'超额':<10}")
    print(f"{'─' * 50}")
    for p in result["periods"]:
        bench_str = f"{p['benchmark_return']:+.1%}" if p["benchmark_return"] is not None else "—"
        excess_str = f"{p['excess_return']:+.1%}" if p["excess_return"] is not None else "—"
        print(f"{p['year']:<6} {p['candidate_count']:<6} {p['portfolio_return']:+.1%}     {bench_str}     {excess_str}")


# ============================================================================
# 便捷函数
# ============================================================================
def quick_backtest(params_overrides: Optional[Dict] = None) -> Dict[str, Any]:
    """
    一键回测：使用默认参数回测最近 5 年。
    """
    current_year = datetime.now().year
    return run_backtest(
        start_year=current_year - 6,
        end_year=current_year - 2,  # 最新年报需要一年后才知收益
        params=params_overrides,
        top_n=10,
    )


def compare_params(param_sets: List[Dict], start_year=2019, end_year=2024, top_n=10):
    """
    比较多组参数的回测表现。

    Args:
        param_sets: [{"name": "默认", "params": {}}, {"name": "宽松", "params": {"roe_min": 12}}, ...]

    Returns:
        [{name, summary}]
    """
    results = []
    for ps in param_sets:
        print(f"\n{'#' * 60}")
        print(f"参数组: {ps['name']}")
        print(f"{'#' * 60}")
        bt = run_backtest(start_year, end_year, params=ps.get("params"), top_n=top_n, verbose=False)
        results.append({"name": ps["name"], "params": ps.get("params"), "summary": bt["summary"]})

    print(f"\n{'=' * 70}")
    print("参数对比")
    print(f"{'=' * 70}")
    print(f"{'参数组':<12} {'期数':<6} {'年化':<10} {'累计':<10} {'胜率':<8} {'夏普':<8}")
    print(f"{'─' * 60}")
    for r in results:
        s = r["summary"]
        print(f"{r['name']:<12} {s['total_periods']:<6} {s['annual_return']:+.1%}     "
              f"{s['total_return']:+.1%}     {s['win_rate']:.0%}      {s['sharpe_ratio']:.2f}")

    return results


# ============================================================================
# 入口
# ============================================================================
if __name__ == "__main__":
    print("回测模块 — 自检")
    print("用法: from backtest import run_backtest, compare_params\n")

    try:
        import akshare
        print(f"akshare: {akshare.__version__}")
    except ImportError:
        print("请先安装 akshare: pip install akshare")
        exit(1)

    print("\n运行快速回测（最近5年）...")
    print("注意：首次运行会拉取大量历史数据，约需 3-10 分钟。\n")

    result = quick_backtest()
    print(f"\n回测完成。")
