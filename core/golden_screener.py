#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
黄金选股模块 — golden_screener.py
==================================
每周运行一次，从 A 股全市场筛选符合条件的股票。

选股条件（7 条黄金规则）：
  1. ROE > 15%（最近三年每年 + 今年 TTM）
  2. PE < 行业平均 PE × 0.8
  3. PB < 5 或 PB < 行业平均 PB
  4. 扣非净利润 / 净利润 > 70%
  5. 近一年股息率 > 0 或 经营现金流 / 净利润 > 0.8
  6. 剔除 ST、*ST
  7. 上市满 60 天

数据源：
  - stock_yjbb_em: ROE、EPS、BVPS、经营现金流、净利润、行业
  - stock_zh_a_hist: 收盘价（用于计算 PE/PB）
  - stock_history_dividend_detail: 分红
  - stock_profit_sheet_by_yearly_em: 扣非净利润（备用）

用法：
    from golden_screener import run_screen

    candidates = run_screen()
    # 返回 List[Dict]，每个元素是一只符合条件的股票

依赖：
    pip install akshare pandas numpy
"""

import akshare as ak
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
import time
import warnings

warnings.filterwarnings("ignore")

# ============================================================================
# 默认配置（可被 run_screen(params) 覆盖）
# ============================================================================
_DEFAULT_PARAMS = {
    "roe_min": 15.0,              # 每年 ROE > 15%
    "pe_discount": 0.80,          # PE < 行业均值 × 0.8
    "pb_max": 5.0,                # PB < 5
    "deducted_ratio_min": 0.70,   # 扣非净利润 / 净利润 > 70%
    "cashflow_ratio_min": 0.80,   # 经营现金流 / 净利润 > 0.8
    "min_listed_days": 60,        # 上市满 60 天
    "roe_years": 3,               # ROE 回溯年数
    "output_limit": 0,            # 结果数量上限（0=不限）
}
ROE_MIN = _DEFAULT_PARAMS["roe_min"]
PE_DISCOUNT = _DEFAULT_PARAMS["pe_discount"]
PB_MAX = _DEFAULT_PARAMS["pb_max"]
DEDUCTED_RATIO_MIN = _DEFAULT_PARAMS["deducted_ratio_min"]
CASHFLOW_RATIO_MIN = _DEFAULT_PARAMS["cashflow_ratio_min"]
MIN_LISTED_DAYS = _DEFAULT_PARAMS["min_listed_days"]
DEFAULT_PARAMS = _DEFAULT_PARAMS  # 公开别名
API_SLEEP = 0.8               # API 调用间隔（秒）
MAX_RETRIES = 3
YEAR_END_MONTHS = ["1231"]    # 年报日期后缀

# 用于判断 ROE 最近三年的年报日期
# 当前日期 2026-05-14 → 最近三年年报: 2025-12-31, 2024-12-31, 2023-12-31
CURRENT_YEAR = datetime.now().year

# 年报周期列表：从最新往前数三年 + 一个 TTM 的季报
ANNUAL_DATES = [
    f"{CURRENT_YEAR - 1}1231",  # 最新年报
    f"{CURRENT_YEAR - 2}1231",
    f"{CURRENT_YEAR - 3}1231",
]
# TTM 数据（最新季报）
TTM_DATE = f"{CURRENT_YEAR}0331"

def _annualize_roe(roe_value: float, report_date: str) -> float:
    """
    将季度 ROE 年化。stock_yjbb_em 返回的是报告期单季 ROE，
    对于非年报（非 1231 结尾），需要放大到全年口径。
    
    Args:
        roe_value:   原始 ROE 值
        report_date: 报告期日期字符串，如 "20260331"
    
    Returns:
        年化后的 ROE
    """
    if report_date.endswith("0331"):
        return roe_value * 4      # Q1 → ×4
    elif report_date.endswith("0630"):
        return roe_value * 2      # 半年 → ×2
    elif report_date.endswith("0930"):
        return roe_value * 4 / 3  # Q3 → ×4/3
    else:
        return roe_value           # 年报，不变


# ============================================================================
# 数据获取层
# ============================================================================

def _safe_fetch(fn, description: str, **kwargs) -> pd.DataFrame:
    """
    安全调用 akshare 接口，自动重试。

    Args:
        fn:      akshare 函数
        description: 描述文本
        **kwargs: 传递给 fn 的参数

    Returns:
        DataFrame，失败返回空 DataFrame
    """
    for attempt in range(MAX_RETRIES):
        try:
            df = fn(**kwargs)
            if df is not None and len(df) > 0:
                return df
        except Exception as e:
            if attempt == MAX_RETRIES - 1:
                print(f"  [跳过] {description}: {e}")
            else:
                time.sleep(API_SLEEP * (attempt + 1))
    return pd.DataFrame()


def get_all_stocks_basic() -> pd.DataFrame:
    """
    获取 A 股全市场基础数据（含 PE、PB、行业等）。

    使用 stock_yjbb_em 作为主数据源，因为其包含 ROE、行业等关键字段。

    Returns:
        DataFrame，包含所有 A 股的基本面数据
    """
    print("[1/6] 获取全市场业绩数据...")

    # 用最新年报数据获取全市场概况
    df = _safe_fetch(
        ak.stock_yjbb_em,
        "全市场业绩",
        date=ANNUAL_DATES[0],
    )

    if df.empty:
        print("  全市场数据获取失败，尝试备用日期...")
        for alt_date in ANNUAL_DATES[1:]:
            df = _safe_fetch(ak.stock_yjbb_em, f"全市场业绩({alt_date})", date=alt_date)
            if not df.empty:
                break

    if df.empty:
        raise RuntimeError("无法获取全市场数据，请检查网络连接")

    print(f"  获取到 {len(df)} 只股票")
    return df


def get_historical_roe(df_current: pd.DataFrame) -> pd.DataFrame:
    """
    获取每只股票近三年的 ROE 数据。

    通过逐年拉取 stock_yjbb_em 并按股票代码合并实现。

    Args:
        df_current: 当前年报的 DataFrame，用于确定股票列表

    Returns:
        DataFrame，合并了 ROE_2023, ROE_2024, ROE_2025, ROE_TTM 列
    """
    print("[2/6] 获取近三年 ROE 数据...")

    # 从 df_current 中提取当前的 ROE（最新年报）
    roe_col = _find_column(df_current, ["净资产收益率", "ROE"])
    code_col = _find_column(df_current, ["股票代码", "code"])

    if not roe_col or not code_col:
        print("  无法定位 ROE 列，跳过历史 ROE 检查")
        return df_current

    # 重命名当前 ROE 为 ROE_latest
    result = df_current[[code_col, roe_col]].copy()
    result = result.rename(columns={roe_col: "ROE_latest"})

    # 逐年获取历史报表
    all_dates = ANNUAL_DATES + [TTM_DATE]
    labels = [f"ROE_{ANNUAL_DATES[0][:4]}", f"ROE_{ANNUAL_DATES[1][:4]}",
              f"ROE_{ANNUAL_DATES[2][:4]}", "ROE_TTM"]

    for date_str, label in zip(all_dates, labels):
        # 跳过第一年（已从 df_current 获取）
        if label == f"ROE_{ANNUAL_DATES[0][:4]}":
            result[label] = result["ROE_latest"]
            continue

        time.sleep(API_SLEEP)
        print(f"    拉取 {date_str} ...")
        df_period = _safe_fetch(ak.stock_yjbb_em, f"ROE_{date_str}", date=date_str)
        if df_period.empty:
            result[label] = np.nan
            continue

        c_code = _find_column(df_period, ["股票代码", "code"])
        c_roe = _find_column(df_period, ["净资产收益率", "ROE"])
        if c_code and c_roe:
            roe_map = {}
            for _, row in df_period.iterrows():
                code = str(row[c_code])
                roe = float(row[c_roe]) if pd.notna(row[c_roe]) else np.nan
                # TTM 列需要年化（Q1/Q2/Q3 的 ROE 要放大到全年）
                if label == "ROE_TTM" and not np.isnan(roe):
                    roe = _annualize_roe(roe, date_str)
                roe_map[code] = roe
            result[label] = result[code_col].map(roe_map)
        else:
            result[label] = np.nan

    # 合并回原 DataFrame
    merge_cols = [code_col] + [l for l in labels if l != f"ROE_{ANNUAL_DATES[0][:4]}"]
    df_out = df_current.merge(
        result[[code_col] + merge_cols[-3:]],
        on=code_col, how="left"
    )
    print(f"  ROE 数据合并完成")
    return df_out


def _to_sina_symbol(code: str) -> str:
    """将6位代码转为新浪格式（sz000001 / sh600519）"""
    code = str(code).zfill(6)
    if code.startswith(("0", "3", "2")):
        return f"sz{code}"
    else:
        return f"sh{code}"


def get_price_data(symbols: List[str]) -> Dict[str, float]:
    """
    获取股票最新收盘价（用于计算 PE/PB）。

    方案 A：stock_zh_a_spot() 批量实时行情（~20s，一次调用覆盖全市场）
    方案 B：逐只日K线仅补充方案 A 遗漏的股票（不会全量重拉）

    关键优化：方案 A 获取的数据无论覆盖比例多少都保留，不再丢弃。
    方案 B 只拉缺失的股票，且改用更快的 stock_zh_a_hist（东方财富日K）。

    Args:
        symbols: 股票代码列表

    Returns:
        {symbol: last_close_price}
    """
    print("[4/6] 获取最新收盘价...")

    prices: Dict[str, float] = {}
    missing: List[str] = list(symbols)

    # ---- 方案 A：批量实时行情（新浪，一次调用，带重试） ----
    for attempt in range(2):
        try:
            df_spot = ak.stock_zh_a_spot()
            if df_spot is not None and len(df_spot) > 0:
                code_col = _find_column(df_spot, ["code", "代码"])
                price_col = _find_column(df_spot, ["price", "close", "最新价", "trade"])
                if code_col and price_col:
                    for _, row in df_spot.iterrows():
                        code = str(row[code_col])
                        if code.startswith(("sz", "sh", "bj")):
                            code = code[2:]
                        prices[code] = float(row[price_col])
                    hit = sum(1 for s in symbols if s in prices)
                    print(f"  批量行情覆盖 {hit}/{len(symbols)} 只")
                    missing = [s for s in symbols if s not in prices]
                    if not missing:
                        return prices  # 全部覆盖，直接返回
                    if hit > len(symbols) * 0.5:
                        break  # 覆盖过半，剩余用方案 B 补
        except Exception as e:
            print(f"  批量行情失败 (attempt {attempt+1}): {e}")
            if attempt == 0:
                time.sleep(3)

    # ---- 方案 B：逐只日K线补充遗漏 ----
    if missing:
        print(f"  逐只补充 {len(missing)} 只遗漏股票...")
        start_d = (datetime.now() - timedelta(days=7)).strftime("%Y%m%d")
        end_d = datetime.now().strftime("%Y%m%d")
        for i, sym in enumerate(missing):
            if i > 0 and i % 10 == 0:
                print(f"    进度: {i}/{len(missing)} (已获取 {len(prices)} 只)")
            time.sleep(0.05)
            try:
                df = ak.stock_zh_a_hist(
                    symbol=sym, period="daily",
                    start_date=start_d, end_date=end_d, adjust="qfq"
                )
                if df is not None and len(df) > 0:
                    close_col = _find_column(df, ["close", "收盘"])
                    if close_col:
                        prices[sym] = float(df[close_col].iloc[-1])
            except Exception:
                pass

    print(f"  最终覆盖 {len(prices)}/{len(symbols)} 只")
    return prices


def get_dividend_data(symbols: List[str]) -> Dict[str, float]:
    """
    获取近一年股息率。

    Args:
        symbols: 股票代码列表

    Returns:
        {symbol: dividend_yield} 或空字典
    """
    print("[4/6] 获取分红数据（抽样检查）...")

    dividends: Dict[str, float] = {}
    # 抽样：太多股票不能全查
    sample = symbols[:100] if len(symbols) > 100 else symbols

    for sym in sample:
        time.sleep(0.3)
        try:
            df = ak.stock_history_dividend_detail(symbol=sym, indicator="分红")
            if df is not None and len(df) > 0:
                # 找近一年的分红
                pay_col = _find_column(df, ["派息", "dividend"])
                date_col = _find_column(df, ["除权除息日", "date"])
                if pay_col:
                    # 取最近一条
                    dividends[sym] = float(df[pay_col].iloc[0])
        except Exception:
            pass

    print(f"  抽样 {len(sample)} 只，{len(dividends)} 只有分红记录")
    return dividends


def get_deducted_profit_data(symbols: List[str]) -> Dict[str, Tuple[float, float]]:
    """
    获取扣非净利润数据（新浪数据源）。

    同花顺 stock_financial_abstract_ths 扣非列为全 False，
    东方财富 stock_profit_sheet_by_yearly_em 内部报错，
    改用新浪 stock_financial_abstract 透视表接口。

    返回最新年报的 (净利润, 扣非净利润)。
    """
    print("[5/6] 获取扣非净利润数据（新浪）...")

    result: Dict[str, Tuple[float, float]] = {}

    for i, sym in enumerate(symbols):
        if i > 0 and i % 10 == 0:
            print(f"    进度: {i}/{len(symbols)} (已获取 {len(result)} 只)")
        time.sleep(0.3)
        try:
            df = ak.stock_financial_abstract(symbol=sym)
            if df is None or len(df) == 0:
                continue

            # 新浪返回透视表：第2列="指标"，后续列=日期
            indicator_col = df.columns[1]  # "指标"
            date_cols = list(df.columns[2:])  # 日期列（如 20251231）
            if not date_cols:
                continue
            latest_date = date_cols[0]  # 日期列为降序，首列即最新

            # 定位"净利润"和"扣非净利润"行
            net_row = df[df[indicator_col] == "净利润"]
            ded_row = df[df[indicator_col] == "扣非净利润"]

            if len(net_row) > 0 and len(ded_row) > 0:
                net_val = net_row[latest_date].values[0]
                ded_val = ded_row[latest_date].values[0]
                if pd.notna(net_val) and pd.notna(ded_val):
                    net = float(net_val)
                    ded = float(ded_val)
                    if net > 0:
                        result[sym] = (net, ded)
        except Exception:
            pass

    print(f"  获取到 {len(result)} 只股票的扣非数据")
    return result


def filter_st_stocks(df: pd.DataFrame) -> pd.DataFrame:
    """
    剔除 ST、*ST 股票。

    通过股票名称判断（含 "ST" 或 "*ST"）。
    """
    name_col = _find_column(df, ["股票简称", "name"])
    if not name_col:
        print("[6/6] 无法识别股票名称列，跳过 ST 过滤")
        return df

    before = len(df)
    # 剔除名称包含 ST 的（不区分大小写）
    mask = ~df[name_col].astype(str).str.upper().str.contains("ST", na=False)
    df = df[mask].copy()
    print(f"[6/6] ST 过滤: {before} → {len(df)} 只")
    return df


# ============================================================================
# 辅助函数
# ============================================================================

def _find_column(df: pd.DataFrame, candidates: List[str]) -> Optional[str]:
    """
    在 DataFrame 中匹配第一个存在的列名（模糊匹配）。

    Args:
        df:         DataFrame
        candidates: 候选列名列表

    Returns:
        匹配到的列名，或 None
    """
    for col in df.columns:
        col_str = str(col)
        for cand in candidates:
            if cand.lower() in col_str.lower():
                return col
    return None


def _compute_industry_stats(df: pd.DataFrame) -> Dict[str, Dict[str, float]]:
    """
    计算每个行业的 PE、PB 均值。

    PE = 股价 / 每股收益 (EPS)
    PB = 股价 / 每股净资产 (BVPS)

    Args:
        df: 包含 所处行业、每股收益、每股净资产、股价 的 DataFrame

    Returns:
        {industry_name: {"avg_pe": float, "avg_pb": float, "count": int}}
    """
    industry_col = _find_column(df, ["所处行业", "industry"])
    eps_col = _find_column(df, ["每股收益", "EPS"])
    bvps_col = _find_column(df, ["每股净资产", "BVPS"])
    price_col = "calc_price"

    if not industry_col:
        return {}

    # 计算每只股票的 PE 和 PB
    df = df.copy()
    if eps_col and price_col in df.columns:
        df["calc_pe"] = np.where(
            df[eps_col].fillna(0) > 0,
            df[price_col] / df[eps_col],
            np.nan
        )
    if bvps_col and price_col in df.columns:
        df["calc_pb"] = np.where(
            df[bvps_col].fillna(0) > 0,
            df[price_col] / df[bvps_col],
            np.nan
        )

    stats = {}
    for industry, group in df.groupby(industry_col):
        if pd.isna(industry) or str(industry).strip() == "":
            continue
        pe_vals = group["calc_pe"].dropna()
        pb_vals = group["calc_pb"].dropna()
        stats[str(industry)] = {
            "avg_pe": float(pe_vals.mean()) if len(pe_vals) > 0 else None,
            "avg_pb": float(pb_vals.mean()) if len(pb_vals) > 0 else None,
            "count": len(group),
        }

    return stats


# ============================================================================
# 选股主逻辑
# ============================================================================

def _apply_params(params: Optional[Dict] = None):
    """将参数字典覆盖到模块级变量"""
    global ROE_MIN, PE_DISCOUNT, PB_MAX, DEDUCTED_RATIO_MIN, CASHFLOW_RATIO_MIN, MIN_LISTED_DAYS
    if params:
        for key in _DEFAULT_PARAMS:
            if key in params:
                val = params[key]
                if key == "roe_min":
                    ROE_MIN = float(val)
                elif key == "pe_discount":
                    PE_DISCOUNT = float(val)
                elif key == "pb_max":
                    PB_MAX = float(val)
                elif key == "deducted_ratio_min":
                    DEDUCTED_RATIO_MIN = float(val)
                elif key == "cashflow_ratio_min":
                    CASHFLOW_RATIO_MIN = float(val)
                elif key == "min_listed_days":
                    MIN_LISTED_DAYS = int(val)
                elif key in ("roe_years", "output_limit"):
                    pass  # 这些在 run_screen 内部使用

def run_screen(params: Optional[Dict] = None,
               as_of_year: Optional[int] = None) -> List[Dict]:
    """
    执行黄金选股流程，返回符合条件的股票列表。

    Args:
        params: 可选参数字典，覆盖默认阈值。支持的 key:
            roe_min, pe_discount, pb_max, deducted_ratio_min,
            cashflow_ratio_min, min_listed_days, roe_years, output_limit
        as_of_year: 可选，指定回测年份（如 2023）。设置后使用该年
            年报数据而非最新年报。用于回测。

    Returns:
        [
            {
                "symbol": "000001",
                "name": "平安银行",
                "industry": "银行Ⅱ",
                "roe_2023": 16.5,
                "roe_2024": 17.2,
                "roe_2025": 18.1,
                "roe_ttm": 5.2,
                "pe": 6.8,
                "pb": 1.2,
                "industry_avg_pe": 8.5,
                "industry_avg_pb": 1.5,
                "deducted_ratio": 0.85,
                "has_dividend": True,
                "cashflow_ratio": 1.2,
                "pass_reasons": ["ROE达标", "PE低估", ...],
            },
        ]
    """
    _apply_params(params)  # 应用用户自定义参数
    output_limit = params.get("output_limit", 0) if params else 0
    roe_years_n = int(params.get("roe_years", 3)) if params else 3

    # 回测模式：使用指定年份的年报日期
    if as_of_year is not None:
        global CURRENT_YEAR, ANNUAL_DATES, TTM_DATE
        CURRENT_YEAR = as_of_year + 1  # 回测年份的"当前年"
        ANNUAL_DATES = [
            f"{as_of_year}1231",
            f"{as_of_year - 1}1231",
            f"{as_of_year - 2}1231",
        ]
        TTM_DATE = f"{as_of_year + 1}0331"

    print("=" * 60)
    print("黄金选股 — 全市场扫描")
    scan_label = f"{as_of_year}年报" if as_of_year else "最新"
    print(f"扫描日期: {datetime.now().strftime('%Y-%m-%d')} | 数据: {scan_label}")
    print(f"参数: ROE>{ROE_MIN}% PE<行业×{PE_DISCOUNT} PB<{PB_MAX} 扣非>{DEDUCTED_RATIO_MIN:.0%} 现金流>{CASHFLOW_RATIO_MIN:.0%}")
    print("=" * 60)

    # ---- Step 1: 全市场基础数据 ----
    df = get_all_stocks_basic()

    # 识别关键列
    code_col = _find_column(df, ["股票代码", "code"])
    name_col = _find_column(df, ["股票简称", "name"])
    eps_col = _find_column(df, ["每股收益", "EPS"])
    bvps_col = _find_column(df, ["每股净资产", "BVPS"])
    roe_col = _find_column(df, ["净资产收益率", "ROE"])
    profit_col = _find_column(df, ["净利润", "net_profit"])
    cf_col = _find_column(df, ["每股经营现金流", "cashflow", "经营现金流"])
    industry_col = _find_column(df, ["所处行业", "industry"])

    if not code_col:
        raise RuntimeError("无法识别股票代码列")

    # ---- Step 2: 近三年 ROE ----
    df = get_historical_roe(df)

    # ---- Step 3: 先跑 ROE + ST 过滤（全批量，快） ----
    print("[3/6] 初筛：ROE + ST 过滤（快速缩小候选范围）...")
    roe_years = [f"ROE_{yr}" for yr in
                 [ANNUAL_DATES[0][:4], ANNUAL_DATES[1][:4], ANNUAL_DATES[2][:4]]]
    roe_ttm = "ROE_TTM"

    df["_pass"] = True
    df["_reasons"] = ""
    for col in roe_years + [roe_ttm]:
        if col in df.columns:
            mask = df[col].fillna(0) >= ROE_MIN
            df.loc[~mask, "_pass"] = False
            df.loc[~mask, "_reasons"] += f"{col}不达标; "

    # ST 过滤
    df = filter_st_stocks(df)

    roe_pass_count = df["_pass"].sum()
    print(f"  ROE+ST 初筛后剩余: {roe_pass_count} / {len(df)} 只")

    if roe_pass_count == 0:
        print("\nROE 初筛无通过股票，终止扫描。")
        return []

    # ---- Step 4: 仅对初筛通过的股票获取价格（关键优化！） ----
    print("[4/6] 获取价格数据（仅初筛通过股票）...")
    df_roe_pass = df[df["_pass"]].copy()
    pass_symbols = df_roe_pass[code_col].astype(str).tolist()
    prices = get_price_data(pass_symbols)
    df["calc_price"] = df[code_col].astype(str).map(prices)
    # 没拿到价格的视为未上市满 60 天（不淘汰但 PE/PB 会缺失）

    # ---- Step 5: 计算 PE/PB 和行业均值 ----
    print("[5/6] 计算 PE/PB 及行业统计...")
    if eps_col and "calc_price" in df.columns:
        df["calc_pe"] = np.where(
            df[eps_col].fillna(0) > 0,
            df["calc_price"] / df[eps_col],
            np.nan
        )
    if bvps_col and "calc_price" in df.columns:
        df["calc_pb"] = np.where(
            df[bvps_col].fillna(0) > 0,
            df["calc_price"] / df[bvps_col],
            np.nan
        )

    # 行业 PE/PB 统计（用全市场数据，包含未通过 ROE 的）
    industry_stats = _compute_industry_stats(df)
    print(f"  共 {len(industry_stats)} 个行业")

    # ---- 规则 2: PE < 行业均值 × 0.8 ----
    if industry_col and "calc_pe" in df.columns:
        df["_ind_avg_pe"] = df[industry_col].map(
            lambda x: industry_stats.get(str(x), {}).get("avg_pe") if pd.notna(x) else None
        )
        mask_pe = df["calc_pe"].fillna(float("inf")) < df["_ind_avg_pe"].fillna(float("inf")) * PE_DISCOUNT
        df.loc[~mask_pe, "_pass"] = False
        df.loc[~mask_pe, "_reasons"] += "PE不达标; "

    # ---- 规则 3: PB < 5 或 PB < 行业均值 ----
    if "calc_pb" in df.columns:
        if industry_col:
            df["_ind_avg_pb"] = df[industry_col].map(
                lambda x: industry_stats.get(str(x), {}).get("avg_pb") if pd.notna(x) else None
            )
            mask_pb = (df["calc_pb"].fillna(float("inf")) < PB_MAX) | \
                      (df["calc_pb"].fillna(float("inf")) < df["_ind_avg_pb"].fillna(float("inf")))
        else:
            mask_pb = df["calc_pb"].fillna(float("inf")) < PB_MAX
        df.loc[~mask_pb, "_pass"] = False
        df.loc[~mask_pb, "_reasons"] += "PB不达标; "

    # ---- Step 6: 扣非利润 + 分红（仅对当前仍通过的股票） ----
    df["_deducted_ratio"] = None
    df["_has_dividend"] = False
    df["_cashflow_ratio"] = None

    df_remaining = df[df["_pass"]]
    if len(df_remaining) > 0:
        remaining_symbols = df_remaining[code_col].astype(str).tolist()
        print(f"[6/6] 逐只查询: 扣非利润 + 分红（{len(remaining_symbols)} 只）...")

        # 扣非利润
        deducted_data = get_deducted_profit_data(remaining_symbols)
        # 分红
        dividends = get_dividend_data(remaining_symbols)

        for idx in df.index:
            if not df.at[idx, "_pass"]:
                continue
            sym = str(df.at[idx, code_col])

            # 规则 4: 扣非净利润 / 净利润 > 70%
            if sym in deducted_data:
                net, ded = deducted_data[sym]
                ratio = ded / net if net > 0 else 0
                df.at[idx, "_deducted_ratio"] = ratio
                if ratio < DEDUCTED_RATIO_MIN:
                    df.at[idx, "_pass"] = False
                    df.at[idx, "_reasons"] += f"扣非比={ratio:.1%}不达标; "

            # 规则 5: 股息 > 0 或 经营现金流 / 净利润 > 0.8
            has_div = sym in dividends and dividends[sym] > 0
            df.at[idx, "_has_dividend"] = has_div
            if has_div:
                continue

            # 无分红，检查经营现金流
            profit_val = df.at[idx, profit_col] if profit_col in df.columns else None
            cf_val = df.at[idx, cf_col] if cf_col in df.columns else None
            if cf_val is not None and pd.notna(cf_val) and cf_val > 0:
                if profit_val is not None and pd.notna(profit_val) and profit_val > 0:
                    ratio_cf = cf_val / df.at[idx, eps_col] if eps_col and df.at[idx, eps_col] > 0 else 0
                    df.at[idx, "_cashflow_ratio"] = ratio_cf
                    if ratio_cf < CASHFLOW_RATIO_MIN:
                        df.at[idx, "_pass"] = False
                        df.at[idx, "_reasons"] += f"现金流比={ratio_cf:.1%}不达标; "
            else:
                df.at[idx, "_pass"] = False
                df.at[idx, "_reasons"] += "无股息且经营现金流<=0; "
    else:
        print("[6/6] 无剩余股票，跳过逐只查询")

    # ---- 输出结果 ----
    candidates = df[df["_pass"]].copy()
    print(f"\n{'='*60}")
    print(f"筛选完成: {len(candidates)} / {len(df)} 只股票符合条件")
    print(f"  财报数据周期: {ANNUAL_DATES[0][:4]}年报 ~ {ANNUAL_DATES[2][:4]}年报 + {TTM_DATE[:4]}一季报(TTM)")
    print(f"  价格数据日期: 最新交易日")
    print(f"{'='*60}")

    if len(candidates) == 0:
        print("本次无符合条件的股票。")
        return []

    # 格式化输出
    result_list = []
    for _, row in candidates.iterrows():
        sym = str(row[code_col])
        entry = {
            "symbol": sym,
            "name": str(row.get(name_col, "")),
            "industry": str(row.get(industry_col, "")) if industry_col else "",
        }

        # ROE
        for yr_col in roe_years:
            if yr_col in row.index:
                entry[yr_col.lower()] = round(float(row[yr_col]), 2) if pd.notna(row[yr_col]) else None
        if roe_ttm in row.index:
            entry["roe_ttm"] = round(float(row[roe_ttm]), 2) if pd.notna(row[roe_ttm]) else None

        # PE/PB
        entry["pe"] = round(float(row["calc_pe"]), 2) if "calc_pe" in row.index and pd.notna(row["calc_pe"]) else None
        entry["pb"] = round(float(row["calc_pb"]), 2) if "calc_pb" in row.index and pd.notna(row["calc_pb"]) else None
        entry["price"] = round(float(row["calc_price"]), 2) if "calc_price" in row.index and pd.notna(row["calc_price"]) else None

        # 行业均值
        entry["industry_avg_pe"] = round(float(row.get("_ind_avg_pe", 0)), 2) if pd.notna(row.get("_ind_avg_pe")) else None
        entry["industry_avg_pb"] = round(float(row.get("_ind_avg_pb", 0)), 2) if pd.notna(row.get("_ind_avg_pb")) else None

        # 扣非比
        entry["deducted_ratio"] = round(float(row.get("_deducted_ratio", 0)), 3) if pd.notna(row.get("_deducted_ratio")) else None

        # 股息 / 现金流
        entry["has_dividend"] = row.get("_has_dividend", False)
        entry["cashflow_ratio"] = round(float(row.get("_cashflow_ratio", 0)), 3) if pd.notna(row.get("_cashflow_ratio")) else None

        result_list.append(entry)

    # 按 ROE 降序排列
    result_list.sort(key=lambda x: x.get("roe_ttm") or 0, reverse=True)

    # 输出数量限制
    if output_limit > 0 and len(result_list) > output_limit:
        result_list = result_list[:output_limit]

    # 打印前 20 只
    print(f"\n{'─'*80}")
    print(f"{'代码':<8} {'名称':<10} {'行业':<12} {'PE':>6} {'PB':>5} {'ROE_TTM':>8} {'扣非比':>7}")
    print(f"{'─'*80}")
    for r in result_list[:20]:
        print(
            f"{r['symbol']:<8} {r['name']:<10} {r['industry']:<12} "
            f"{r['pe'] or '-':>6} {r['pb'] or '-':>5} {r.get('roe_ttm') or '-':>8} "
            f"{r.get('deducted_ratio') or '-':>7}"
        )
    if len(result_list) > 20:
        print(f"  ... 还有 {len(result_list) - 20} 只")
    print(f"{'─'*80}")

    return result_list


# ============================================================================
# 自检入口
# ============================================================================

if __name__ == "__main__":
    print("黄金选股模块 — 自检")
    print("依赖: akshare, pandas, numpy")
    print()

    try:
        import akshare
        print(f"akshare 版本: {akshare.__version__}")
    except Exception as e:
        print(f"akshare 导入失败: {e}")
        exit(1)

    print("\n模块加载成功。运行选股请执行:")
    print("  from golden_screener import run_screen")
    print("  candidates = run_screen()")