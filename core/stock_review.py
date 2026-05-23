#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
单只股票复盘模块 — stock_review.py
===================================
对单只 A 股进行全面复盘，输出基本面 + 技术面 + 估值综合报告。

用法：
    from stock_review import review_stock

    report = review_stock("000001")
    print(report["text"])        # 文本报告
    print(report["summary"])     # 一句话总结
    report["data"]               # 结构化数据

    也可直接运行：
    python stock_review.py 000001

依赖：
    pip install akshare pandas numpy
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

# ── 工具函数 ──────────────────────────────────────────────────


def _safe_fetch(fn, label: str, **kwargs):
    """带重试的 API 调用"""
    for attempt in range(3):
        try:
            result = fn(**kwargs)
            if isinstance(result, pd.DataFrame) and not result.empty:
                return result
            if isinstance(result, dict) and result:
                return result
            if attempt < 2:
                time.sleep(1.0)
        except Exception as e:
            if attempt == 2:
                print(f"  [{label}] 获取失败: {e}")
            time.sleep(1.5)
    return pd.DataFrame() if isinstance(fn.__name__, str) else {}


def _find_column(df: pd.DataFrame, candidates: List[str]) -> Optional[str]:
    """在 DataFrame 的列名中查找第一个匹配的列名"""
    import re
    for c in candidates:
        if c in df.columns:
            return c
    for c in candidates:
        pattern = re.compile(re.escape(c), re.IGNORECASE)
        for col in df.columns:
            if pattern.search(str(col)):
                return col
    return None


def _clean_numeric(val) -> Optional[float]:
    """清洗数值"""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val) if not np.isnan(float(val)) else None
    try:
        v = float(val)
        return v if not np.isnan(v) else None
    except (ValueError, TypeError):
        return None


# ── 数据获取 ──────────────────────────────────────────────────


def _get_basic_info(symbol: str) -> Dict[str, Any]:
    """获取股票基本信息（带重试+降级）"""
    import akshare as ak
    for attempt in range(3):
        try:
            df = ak.stock_individual_info_em(symbol=symbol)
            if df is not None and len(df) > 0:
                result = {}
                for _, row in df.iterrows():
                    key = str(row["item"]).strip()
                    val = str(row["value"]).strip()
                    result[key] = val
                return result
        except Exception as e:
            if attempt == 2:
                print(f"  获取基本信息失败(已重试3次): {e}")
            else:
                time.sleep(2.0)
    # 降级：用 stock_yjbb_em 获取名称+行业
    print("  降级: 尝试从业绩报表获取名称与行业...")
    try:
        df_all = _safe_fetch(ak.stock_yjbb_em, "基本信息降级", date=f"{datetime.now().year - 1}1231")
        code_col = _find_column(df_all, ["股票代码", "code"])
        name_col = _find_column(df_all, ["股票简称", "name"])
        ind_col = _find_column(df_all, ["所处行业", "行业", "industry"])
        if code_col and name_col:
            mask = df_all[code_col].astype(str).str.strip() == symbol.strip()
            if mask.any():
                result = {"股票简称": str(df_all.loc[mask, name_col].iloc[0])}
                if ind_col:
                    result["行业"] = str(df_all.loc[mask, ind_col].iloc[0])
                return result
    except Exception:
        pass
    return {}


def _get_price_history(symbol: str, years: int = 3) -> pd.DataFrame:
    """获取历史日线数据（前复权）"""
    import akshare as ak
    end_date = datetime.now().strftime("%Y%m%d")
    start_date = (datetime.now() - timedelta(days=years * 366)).strftime("%Y%m%d")
    df = _safe_fetch(
        ak.stock_zh_a_hist,
        f"价格历史({symbol})",
        symbol=symbol,
        period="daily",
        start_date=start_date,
        end_date=end_date,
        adjust="qfq",
    )
    if df.empty:
        return df
    date_col = _find_column(df, ["日期", "date"])
    if date_col:
        df[date_col] = pd.to_datetime(df[date_col])
    return df


def _get_financial_trends(symbol: str) -> pd.DataFrame:
    """获取多年财务指标趋势"""
    import akshare as ak
    df = _safe_fetch(ak.stock_financial_abstract, f"财务摘要({symbol})", symbol=symbol)
    return df


def _get_dividend_history(symbol: str) -> pd.DataFrame:
    """获取分红历史"""
    import akshare as ak
    df = _safe_fetch(
        ak.stock_history_dividend_detail,
        f"分红({symbol})",
        symbol=symbol,
        indicator="分红",
    )
    return df


def _get_industry_pe_pb(basic: Dict) -> Dict[str, Any]:
    """获取行业平均 PE/PB（使用 stock_yjbb_em 批量拉取后计算）"""
    import akshare as ak
    industry = basic.get("行业", basic.get("所处行业", ""))

    current_year = datetime.now().year
    date_str = f"{current_year - 1}1231"
    df_all = _safe_fetch(ak.stock_yjbb_em, "全市场(行业对比)", date=date_str)
    if df_all.empty:
        return {"industry": industry, "industry_pe": None, "industry_pb": None, "industry_roe": None}

    ind_col = _find_column(df_all, ["所处行业", "行业", "industry"])
    pe_col = _find_column(df_all, ["市盈率", "PE", "pe"])
    pb_col = _find_column(df_all, ["市净率", "PB", "pb"])
    roe_col = _find_column(df_all, ["净资产收益率", "ROE", "roe"])

    if not ind_col or not industry:
        return {"industry": industry, "industry_pe": None, "industry_pb": None, "industry_roe": None}

    industry_mask = df_all[ind_col].astype(str).str.contains(industry, na=False)
    if industry_mask.sum() == 0:
        industry_mask = df_all[ind_col].astype(str).apply(
            lambda x: any(w in str(x) for w in industry[:4]) if len(industry) >= 4 else False
        )

    df_ind = df_all[industry_mask]
    result = {"industry": industry, "industry_count": len(df_ind)}

    if pe_col:
        pe_vals = pd.to_numeric(df_ind[pe_col], errors="coerce").dropna()
        pe_vals = pe_vals[(pe_vals > 0) & (pe_vals < 1000)]
        result["industry_pe"] = float(pe_vals.median()) if len(pe_vals) > 0 else None

    if pb_col:
        pb_vals = pd.to_numeric(df_ind[pb_col], errors="coerce").dropna()
        pb_vals = pb_vals[(pb_vals > 0) & (pb_vals < 100)]
        result["industry_pb"] = float(pb_vals.median()) if len(pb_vals) > 0 else None

    if roe_col:
        roe_vals = pd.to_numeric(df_ind[roe_col], errors="coerce").dropna()
        roe_vals = roe_vals[(roe_vals > -100) & (roe_vals < 100)]
        result["industry_roe"] = float(roe_vals.median()) if len(roe_vals) > 0 else None

    return result


# ── 分析计算 ──────────────────────────────────────────────────


def _analyze_price(df_price: pd.DataFrame) -> Dict[str, Any]:
    """技术面分析"""
    result = {}
    if df_price.empty:
        return result

    date_col = _find_column(df_price, ["日期", "date"])
    close_col = _find_column(df_price, ["收盘", "close"])
    high_col = _find_column(df_price, ["最高", "high"])
    low_col = _find_column(df_price, ["最低", "low"])

    if not close_col or not date_col:
        return result

    closes = df_price[close_col].dropna()
    if len(closes) == 0:
        return result

    result["latest_price"] = float(closes.iloc[-1])
    result["latest_date"] = str(df_price[date_col].iloc[-1])[:10]
    result["data_days"] = len(closes)

    # 1年区间
    if date_col:
        one_year_ago = pd.Timestamp.now() - timedelta(days=365)
        df_1y = df_price[df_price[date_col] >= one_year_ago]
        if len(df_1y) > 0:
            result["high_1y"] = float(df_1y[high_col].max()) if high_col else float(df_1y[close_col].max())
            result["low_1y"] = float(df_1y[low_col].min()) if low_col else float(df_1y[close_col].min())
            if df_1y[close_col].iloc[0] > 0:
                result["return_1y"] = float(closes.iloc[-1] / df_1y[close_col].iloc[0] - 1)

    # 均线
    for ma_days in [5, 10, 20, 60, 120, 250]:
        if len(closes) >= ma_days:
            result[f"MA{ma_days}"] = float(closes.rolling(ma_days).mean().iloc[-1])

    # 近期涨跌
    for days in [5, 20, 60]:
        if len(closes) > days:
            change = float((closes.iloc[-1] / closes.iloc[-days] - 1) * 100)
            result[f"change_{days}d"] = change

    # 波动率 (20日)
    if len(closes) >= 20:
        returns = closes.pct_change().dropna()
        if len(returns) >= 20:
            result["volatility_20d"] = float(returns.tail(20).std() * np.sqrt(252))

    # 最高/最低距今
    if len(closes) >= 250:
        all_time_high = closes.max()
        all_time_low = closes.min()
        if all_time_high > 0:
            result["pct_from_high"] = float((closes.iloc[-1] / all_time_high - 1) * 100)
        if all_time_low > 0:
            result["pct_from_low"] = float((closes.iloc[-1] / all_time_low - 1) * 100)

    return result


def _analyze_financial(df_fin: pd.DataFrame) -> Dict[str, Any]:
    """财务趋势分析"""
    result = {"periods": [], "trends": {}}
    if df_fin.empty:
        return result

    indicator_col = _find_column(df_fin, ["指标", "indicator"])
    if not indicator_col:
        return result

    # 找到所有日期列，按时间降序排列（最新在前）
    date_cols = []
    for c in df_fin.columns:
        try:
            int(str(c))
            date_cols.append(c)
        except ValueError:
            continue
    date_cols.sort(reverse=True)  # 降序：20260331, 20251231, ...

    if not date_cols:
        return result

    # 只取年报(1231) + 最新一期
    annual_cols = [c for c in date_cols if c.endswith("1231")]
    annual_cols.sort()  # 升序
    latest_col = date_cols[0] if date_cols else None
    if latest_col and latest_col not in annual_cols:
        review_cols = [latest_col] + annual_cols[-4:]
    else:
        review_cols = annual_cols[-4:]

    result["review_periods"] = review_cols

    # 关键指标映射
    key_indicators = {
        "EPS": ["每股收益", "EPS"],
        "ROE": ["净资产收益率", "ROE"],
        "net_profit": ["净利润", "归母净利润"],
        "deducted_profit": ["扣非净利润"],
        "revenue": ["营业总收入", "营业收入"],
        "gross_margin": ["毛利率", "销售毛利率"],
        "net_margin": ["净利率", "销售净利率"],
        "cashflow_ratio": ["经营现金流/营业收入"],
        "bvps": ["每股净资产"],
        "revenue_growth": ["营业收入同比增长"],
        "profit_growth": ["归母净利润同比增长"],
    }

    for key, patterns in key_indicators.items():
        for pat in patterns:
            mask = df_fin[indicator_col].astype(str).str.contains(pat, na=False)
            if mask.any():
                row_idx = mask.idxmax()
                row = df_fin.loc[row_idx]
                vals = {}
                for c in review_cols:
                    if c in df_fin.columns:
                        v = _clean_numeric(row[c])
                        if v is not None:
                            vals[c] = v
                if vals:
                    result["trends"][key] = vals
                break

    return result


def _analyze_dividend(df_div: pd.DataFrame) -> Dict[str, Any]:
    """分红分析"""
    result = {"records": [], "total_years": 0, "consecutive_years": 0, "latest_yield": None}
    if df_div.empty:
        return result

    div_col = _find_column(df_div, ["股息", "派息"])
    date_col = _find_column(df_div, ["除权除息日", "除权日", "date"])

    if not div_col or not date_col:
        return result

    df_div = df_div.copy()
    df_div[date_col] = pd.to_datetime(df_div[date_col], errors="coerce")
    df_div = df_div.dropna(subset=[date_col])
    df_div = df_div.sort_values(date_col, ascending=False)

    df_div["year"] = df_div[date_col].dt.year
    years = sorted(df_div["year"].unique(), reverse=True)

    for year in years[:5]:
        df_y = df_div[df_div["year"] == year]
        total_div = pd.to_numeric(df_y[div_col], errors="coerce").sum()
        result["records"].append({
            "year": int(year),
            "dividend_per_share": float(total_div) if not pd.isna(total_div) else 0.0,
        })

    result["total_years"] = len(years)
    consecutive = 0
    expected = datetime.now().year
    for y in sorted(years, reverse=True):
        if y == expected or y == expected - 1:
            consecutive += 1
            expected = y - 1
        else:
            break
    result["consecutive_years"] = consecutive

    if result["records"]:
        result["latest_yield"] = result["records"][0]["dividend_per_share"]

    return result


def _analyze_valuation(
    df_price: pd.DataFrame, df_fin: pd.DataFrame, industry: Dict
) -> Dict[str, Any]:
    """估值分析"""
    result = {}

    # 从财务摘要中提取 EPS 和 BVPS
    indicator_col = _find_column(df_fin, ["指标", "indicator"])
    if indicator_col and not df_fin.empty:
        date_cols = [c for c in df_fin.columns if str(c).isdigit()]
        latest_date = date_cols[0] if date_cols else None

        for pat in ["每股收益", "EPS"]:
            mask = df_fin[indicator_col].astype(str).str.contains(pat, na=False)
            if mask.any() and latest_date:
                eps_val = _clean_numeric(df_fin.loc[mask.idxmax(), latest_date])
                if eps_val is not None:
                    result["eps_ttm"] = eps_val
                    break

        for pat in ["每股净资产"]:
            mask = df_fin[indicator_col].astype(str).str.contains(pat, na=False)
            if mask.any() and latest_date:
                bvps_val = _clean_numeric(df_fin.loc[mask.idxmax(), latest_date])
                if bvps_val is not None:
                    result["bvps"] = bvps_val
                    break

    # 计算 PE/PB
    close_col = _find_column(df_price, ["收盘", "close"])
    if close_col is not None and not df_price.empty:
        price = float(df_price[close_col].iloc[-1])
        result["price"] = price

        eps = result.get("eps_ttm")
        if eps and eps > 0:
            result["pe_ttm"] = price / eps

        bvps = result.get("bvps")
        if bvps and bvps > 0:
            result["pb"] = price / bvps

    # 行业对比
    result["industry"] = industry.get("industry", "")
    if result.get("pe_ttm") and industry.get("industry_pe"):
        result["pe_vs_industry"] = result["pe_ttm"] / industry["industry_pe"]
    if result.get("pb") and industry.get("industry_pb"):
        result["pb_vs_industry"] = result["pb"] / industry["industry_pb"]

    # PE/PB 历史分位
    if close_col and not df_price.empty:
        closes = df_price[close_col].dropna()
        if len(closes) >= 250:
            current_p = closes.iloc[-1]
            result["price_percentile_1y"] = float((closes.tail(250) < current_p).sum() / 250)

    return result


def _analyze_industry_position(symbol: str, basic: Dict, val_ana: Dict, fin_ana: Dict) -> Dict[str, Any]:
    """行业地位分析：规模/盈利/成长/估值 四维评分"""
    import akshare as ak

    industry = basic.get("行业", basic.get("所处行业", ""))
    if not industry:
        return {"error": "未获取到行业信息"}

    result = {"industry": industry, "company_count": 0}

    current_year = datetime.now().year
    date_str = f"{current_year - 1}1231"
    print(f"    拉取全市场数据({date_str})，用于行业排名...")
    df_all = _safe_fetch(ak.stock_yjbb_em, "行业排名(全市场)", date=date_str)
    if df_all.empty:
        return {"error": "行业排名数据获取失败"}

    code_col = _find_column(df_all, ["股票代码", "code", "symbol"])
    ind_col = _find_column(df_all, ["所处行业", "行业", "industry"])
    pe_col = _find_column(df_all, ["市盈率", "PE"])
    pb_col = _find_column(df_all, ["市净率", "PB"])
    roe_col = _find_column(df_all, ["净资产收益率", "ROE"])
    rev_col = _find_column(df_all, ["营业总收入", "营业收入", "revenue"])
    profit_col = _find_column(df_all, ["净利润", "net_profit", "归母净利润"])
    rev_g_col = _find_column(df_all, ["营业收入同比增长", "营收同比", "revenue_growth"])
    pf_g_col = _find_column(df_all, ["净利润同比增长", "利润同比", "profit_growth"])

    if not ind_col:
        return {"error": "未找到行业列"}

    mask = df_all[ind_col].astype(str).str.contains(industry, na=False)
    if mask.sum() < 2:
        kw = industry[:4] if len(industry) >= 4 else industry
        mask = df_all[ind_col].astype(str).apply(
            lambda x: kw in str(x) if isinstance(x, str) else False
        )

    df_ind = df_all[mask].copy()
    if len(df_ind) < 2:
        kw2 = ''.join([c for c in industry if '\u4e00' <= c <= '\u9fff'][:2])
        if kw2:
            mask = df_all[ind_col].astype(str).apply(
                lambda x: kw2 in str(x) if isinstance(x, str) else False
            )
            df_ind = df_all[mask].copy()

    result["company_count"] = len(df_ind)
    if len(df_ind) < 2:
        return {"error": f"同行业匹配仅 {len(df_ind)} 只，无法排名"}

    print(f"    同行业匹配: {len(df_ind)} 只股票")

    if code_col:
        target_mask = df_ind[code_col].astype(str).str.strip() == symbol.strip()
        if not target_mask.any():
            target_mask = df_ind[code_col].astype(str).str.contains(symbol, na=False)
    else:
        target_mask = pd.Series(False, index=df_ind.index)

    def _rank_pct(series, ascending=True):
        vals = pd.to_numeric(series, errors="coerce")
        if ascending:
            rank = vals.rank(ascending=True, pct=True)
        else:
            rank = vals.rank(ascending=False, pct=True)
        return rank.fillna(0.5)

    def _safe_pct(col, ascending=True):
        if col:
            return _rank_pct(df_ind[col], ascending)
        return pd.Series(0.5, index=df_ind.index)

    def _get_my_val(col):
        if col is None:
            return None
        try:
            return float(df_ind.loc[target_mask, col].iloc[0])
        except (IndexError, ValueError):
            return None

    def _get_my_pct(pct_series):
        try:
            return float(pct_series[target_mask].iloc[0])
        except (IndexError, ValueError):
            return None

    scale_pct = _safe_pct(profit_col, ascending=False)
    scale_pct2 = _safe_pct(rev_col, ascending=False)
    my_profit = _get_my_val(profit_col)
    my_revenue = _get_my_val(rev_col)
    my_scale_pct = _get_my_pct(scale_pct)
    my_scale_pct2 = _get_my_pct(scale_pct2)

    roe_pct = _safe_pct(roe_col, ascending=False)
    my_roe = _get_my_val(roe_col)
    my_roe_pct = _get_my_pct(roe_pct)

    rev_g_pct = _safe_pct(rev_g_col, ascending=False)
    pf_g_pct = _safe_pct(pf_g_col, ascending=False)
    my_rev_g = _get_my_val(rev_g_col)
    my_pf_g = _get_my_val(pf_g_col)
    my_rev_g_pct = _get_my_pct(rev_g_pct)
    my_pf_g_pct = _get_my_pct(pf_g_pct)

    pe_pct = _safe_pct(pe_col, ascending=True)
    pb_pct = _safe_pct(pb_col, ascending=True)
    my_pe = _get_my_val(pe_col)
    my_pb = _get_my_val(pb_col)
    my_pe_pct = _get_my_pct(pe_pct)
    my_pb_pct = _get_my_pct(pb_pct)

    composite = 0.0
    weights_applied = 0.0
    dims = {}

    if my_scale_pct is not None:
        dims["净利润排名"] = {"pct": my_scale_pct, "weight": 0.15, "value": my_profit}
        composite += my_scale_pct * 0.15; weights_applied += 0.15
    if my_scale_pct2 is not None:
        dims["营收排名"] = {"pct": my_scale_pct2, "weight": 0.15, "value": my_revenue}
        composite += my_scale_pct2 * 0.15; weights_applied += 0.15
    if my_roe_pct is not None:
        dims["ROE排名"] = {"pct": my_roe_pct, "weight": 0.35, "value": my_roe}
        composite += my_roe_pct * 0.35; weights_applied += 0.35
    if my_rev_g_pct is not None:
        dims["营收增速排名"] = {"pct": my_rev_g_pct, "weight": 0.10, "value": my_rev_g}
        composite += my_rev_g_pct * 0.10; weights_applied += 0.10
    if my_pf_g_pct is not None:
        dims["利润增速排名"] = {"pct": my_pf_g_pct, "weight": 0.10, "value": my_pf_g}
        composite += my_pf_g_pct * 0.10; weights_applied += 0.10
    if my_pe_pct is not None:
        dims["PE排名"] = {"pct": my_pe_pct, "weight": 0.075, "value": my_pe}
        composite += my_pe_pct * 0.075; weights_applied += 0.075
    if my_pb_pct is not None:
        dims["PB排名"] = {"pct": my_pb_pct, "weight": 0.075, "value": my_pb}
        composite += my_pb_pct * 0.075; weights_applied += 0.075

    if weights_applied > 0:
        composite /= weights_applied

    if composite <= 0.15:
        rating = "龙头 ★★★"
    elif composite <= 0.35:
        rating = "一线 ★★"
    elif composite <= 0.65:
        rating = "二线 ★"
    else:
        rating = "边缘"

    result["dimensions"] = dims
    result["composite"] = composite
    result["rating"] = rating

    if pe_col:
        pe_vals = pd.to_numeric(df_ind[pe_col], errors="coerce").dropna()
        pe_vals = pe_vals[(pe_vals > 0) & (pe_vals < 1000)]
        result["industry_pe_median"] = float(pe_vals.median()) if len(pe_vals) > 0 else None
    if pb_col:
        pb_vals = pd.to_numeric(df_ind[pb_col], errors="coerce").dropna()
        pb_vals = pb_vals[(pb_vals > 0) & (pb_vals < 100)]
        result["industry_pb_median"] = float(pb_vals.median()) if len(pb_vals) > 0 else None
    if roe_col:
        roe_vals = pd.to_numeric(df_ind[roe_col], errors="coerce").dropna()
        roe_vals = roe_vals[(roe_vals > -100) & (roe_vals < 100)]
        result["industry_roe_median"] = float(roe_vals.median()) if len(roe_vals) > 0 else None

    return result


# ── 产业链知识库 ──────────────────────────────────────────────

# 行业→产业链位置 + 上下游关键词映射
INDUSTRY_CHAIN = {
    "银行": {"pos": "金融服务", "上游": ["金融科技", "IT服务", "软件开发"], "下游": ["房地产", "制造业", "消费"], "chain_type": "中游-资金中介"},
    "白酒": {"pos": "食品饮料", "上游": ["粮食种植", "包装材料", "玻璃"], "下游": ["批发零售", "餐饮", "电商"], "chain_type": "中游-品牌制造"},
    "食品饮料": {"pos": "消费品", "上游": ["农业", "农产品加工", "食品添加剂"], "下游": ["批发零售", "餐饮", "电商"], "chain_type": "中游-品牌制造"},
    "医药生物": {"pos": "医药", "上游": ["化学原料药", "化工", "生物制品"], "下游": ["医疗服务", "医药商业", "零售药店"], "chain_type": "中游-研发制造"},
    "医药": {"pos": "医药", "上游": ["化学原料药", "化工"], "下游": ["医疗服务", "医药商业"], "chain_type": "中游-研发制造"},
    "电子": {"pos": "电子", "上游": ["半导体", "电子元器件", "材料"], "下游": ["消费电子", "通信设备", "汽车电子"], "chain_type": "中游-精密制造"},
    "汽车": {"pos": "汽车", "上游": ["汽车零部件", "钢铁", "橡胶", "有色金属"], "下游": ["汽车经销商", "售后", "出行"], "chain_type": "中游-整车集成"},
    "房地产": {"pos": "房地产", "上游": ["建筑建材", "钢铁", "水泥"], "下游": ["家装", "物业管理", "家电"], "chain_type": "中游-开发运营"},
    "电力设备": {"pos": "新能源", "上游": ["有色金属", "硅料", "稀土"], "下游": ["电网", "光伏电站", "储能"], "chain_type": "中游-设备制造"},
    "计算机": {"pos": "信息技术", "上游": ["电子元器件", "芯片"], "下游": ["各行业信息化", "互联网"], "chain_type": "中游-软件服务"},
    "通信": {"pos": "通信", "上游": ["光器件", "芯片", "光纤"], "下游": ["运营商", "互联网", "物联网"], "chain_type": "中游-设备服务"},
    "传媒": {"pos": "传媒", "上游": ["内容制作", "广告代理"], "下游": ["广告主", "用户", "品牌方"], "chain_type": "下游-内容分发"},
    "机械设备": {"pos": "机械", "上游": ["钢铁", "零部件", "液压"], "下游": ["制造业", "基建", "采矿"], "chain_type": "中游-装备制造"},
    "机械": {"pos": "机械", "上游": ["钢铁", "零部件"], "下游": ["制造业", "基建"], "chain_type": "中游-装备制造"},
    "基础化工": {"pos": "化工", "上游": ["石油石化", "矿产", "天然气"], "下游": ["医药", "农业", "纺织"], "chain_type": "上游-原材料"},
    "化工": {"pos": "化工", "上游": ["石油石化", "矿产"], "下游": ["医药", "农业", "纺织"], "chain_type": "上游-原材料"},
    "有色金属": {"pos": "有色", "上游": ["矿产", "采掘"], "下游": ["制造", "建筑", "电力"], "chain_type": "上游-资源"},
    "钢铁": {"pos": "钢铁", "上游": ["铁矿石", "焦煤"], "下游": ["建筑", "汽车", "机械"], "chain_type": "上游-原材料"},
    "建筑装饰": {"pos": "建筑", "上游": ["建材", "钢铁", "设计"], "下游": ["房地产", "基建", "公用事业"], "chain_type": "下游-施工"},
    "建筑": {"pos": "建筑", "上游": ["建材", "钢铁"], "下游": ["房地产", "基建"], "chain_type": "下游-施工"},
    "交通运输": {"pos": "交运", "上游": ["能源", "燃油", "装备"], "下游": ["物流", "贸易", "电商"], "chain_type": "中游-基础设施"},
    "公用事业": {"pos": "公用", "上游": ["能源", "煤炭", "天然气"], "下游": ["全社会", "工业", "居民"], "chain_type": "下游-基础设施"},
    "国防军工": {"pos": "军工", "上游": ["电子元器件", "材料", "发动机"], "下游": ["政府"], "chain_type": "下游-终端"},
    "农林牧渔": {"pos": "农业", "上游": ["种子", "化肥", "农药"], "下游": ["食品加工", "批发", "零售"], "chain_type": "上游-初级产品"},
    "纺织服饰": {"pos": "纺织", "上游": ["化纤", "棉花", "染料"], "下游": ["服装品牌", "零售", "电商"], "chain_type": "中游-制造"},
    "轻工制造": {"pos": "轻工", "上游": ["造纸", "木材", "塑料"], "下游": ["包装", "家居", "消费"], "chain_type": "中游-制造"},
    "家用电器": {"pos": "家电", "上游": ["电子元器件", "塑料", "钢材"], "下游": ["零售", "房地产", "消费者"], "chain_type": "下游-终端"},
    "商贸零售": {"pos": "零售", "上游": ["各行业品牌商", "物流"], "下游": ["消费者"], "chain_type": "下游-渠道"},
    "社会服务": {"pos": "服务", "上游": ["物业", "人力", "IT"], "下游": ["消费者", "企业"], "chain_type": "下游-终端"},
    "煤炭": {"pos": "煤炭", "上游": ["采矿设备", "工程"], "下游": ["电力", "钢铁", "化工"], "chain_type": "上游-能源"},
    "石油石化": {"pos": "石化", "上游": ["油气开采", "勘探"], "下游": ["化工", "交通", "塑料"], "chain_type": "上游-能源"},
    "环保": {"pos": "环保", "上游": ["设备制造", "化工"], "下游": ["政府", "工业企业"], "chain_type": "下游-基础设施"},
}


def _analyze_industry_chain(basic: Dict, fin_ana: Dict) -> Dict[str, Any]:
    """产业链分析：位置 + 议价能力 + 景气度判断"""
    industry = basic.get("行业", basic.get("所处行业", ""))
    if not industry:
        return {"error": "未获取到行业信息"}

    chain_info = None
    for kw, info in INDUSTRY_CHAIN.items():
        if kw in industry:
            chain_info = info
            break
    if not chain_info:
        kw2 = industry[:2] if len(industry) >= 2 else industry
        for kw, info in INDUSTRY_CHAIN.items():
            if kw2 in kw or kw in industry:
                chain_info = info
                break

    result = {
        "industry": industry,
        "chain_position": chain_info.get("pos", industry) if chain_info else industry,
        "chain_type": chain_info.get("chain_type", "未知") if chain_info else "未知",
        "upstream": chain_info.get("上游", []) if chain_info else [],
        "downstream": chain_info.get("下游", []) if chain_info else [],
    }

    trends = fin_ana.get("trends", {})
    periods = fin_ana.get("review_periods", [])
    latest = periods[0] if periods else None

    gm_data = trends.get("gross_margin", {})
    gm_latest = gm_data.get(latest) if latest else None
    if gm_latest is not None:
        result["gross_margin"] = gm_latest

    nm_data = trends.get("net_margin", {})
    nm_latest = nm_data.get(latest) if latest else None
    if nm_latest is not None:
        result["net_margin"] = nm_latest

    cf_data = trends.get("cashflow_ratio", {})
    cf_latest = cf_data.get(latest) if latest else None
    if cf_latest is not None:
        result["cashflow_ratio"] = cf_latest

    chain_type = result["chain_type"]
    if "上游" in chain_type:
        result["position"] = "上游-原材料/资源"
    elif "下游" in chain_type:
        result["position"] = "下游-终端/渠道"
    else:
        result["position"] = "中游-制造/服务"

    score = 0
    details = []

    if gm_latest is not None:
        if gm_latest >= 50:
            score += 3
            details.append(f"毛利率 {gm_latest:.1f}% → 极高，强定价权")
        elif gm_latest >= 30:
            score += 2
            details.append(f"毛利率 {gm_latest:.1f}% → 较高，有一定议价能力")
        elif gm_latest >= 15:
            score += 1
            details.append(f"毛利率 {gm_latest:.1f}% → 一般，竞争较激烈")
        else:
            details.append(f"毛利率 {gm_latest:.1f}% → 偏低，产业链弱势")

    if nm_latest is not None:
        if nm_latest >= 20:
            score += 2
            details.append(f"净利率 {nm_latest:.1f}% → 优秀，成本控制强")
        elif nm_latest >= 10:
            score += 1
            details.append(f"净利率 {nm_latest:.1f}% → 良好")
        else:
            details.append(f"净利率 {nm_latest:.1f}% → 偏低")

    if cf_latest is not None:
        if cf_latest >= 1.0:
            score += 2
            details.append(f"经营现金流/营收 {cf_latest:.2f} → 健康，回款强")
        elif cf_latest >= 0.5:
            score += 1
            details.append(f"经营现金流/营收 {cf_latest:.2f} → 正常")
        else:
            details.append(f"经营现金流/营收 {cf_latest:.2f} → 偏弱")

    if score >= 6:
        bargain_level = "强势 (★★★)"
    elif score >= 4:
        bargain_level = "较强 (★★)"
    elif score >= 2:
        bargain_level = "一般 (★)"
    else:
        bargain_level = "弱势"

    result["bargain_score"] = score
    result["bargain_level"] = bargain_level
    result["bargain_details"] = details

    # 产业链位置描述
    pos_desc = []
    if "上游" in result["position"]:
        pos_desc.append("位于产业链上游(原材料/资源端)，受益于资源稀缺性，但受下游需求波动影响。")
    elif "下游" in result["position"]:
        pos_desc.append("位于产业链下游(终端/渠道端)，直接面对消费者，品牌和渠道是核心竞争力。")
    else:
        pos_desc.append("位于产业链中游(制造/服务端)，受上下游双向挤压，技术壁垒和成本控制至关重要。")

    if gm_latest and gm_latest >= 30 and "中游" in result["position"]:
        pos_desc.append("中游企业获高毛利率，表明具备较强技术壁垒或品牌溢价，能有效抵抗上下游挤压。")
    elif gm_latest and gm_latest < 15 and "中游" in result["position"]:
        pos_desc.append("中游企业毛利率偏低，成本传导能力弱，需关注上游涨价和下游压价风险。")

    result["position_desc"] = " ".join(pos_desc)

    # ── 上下游代表性公司 ──
    import akshare as ak
    upstream_kw = result.get("upstream", [])
    downstream_kw = result.get("downstream", [])
    if upstream_kw or downstream_kw:
        try:
            df_all = _safe_fetch(ak.stock_yjbb_em, "产业链公司", date=f"{datetime.now().year - 1}1231")
            if not df_all.empty:
                ind_col2 = _find_column(df_all, ["所处行业", "行业", "industry"])
                code_col2 = _find_column(df_all, ["股票代码", "code"])
                name_col2 = _find_column(df_all, ["股票简称", "name"])
                rev_col2 = _find_column(df_all, ["营业总收入", "营业收入", "revenue"])
                if ind_col2 and code_col2 and name_col2:
                    up_companies = []
                    for kw in upstream_kw[:3]:
                        mask = df_all[ind_col2].astype(str).str.contains(kw, na=False)
                        if mask.any():
                            sub = df_all[mask].copy()
                            if rev_col2:
                                sub["_rev"] = pd.to_numeric(sub[rev_col2], errors="coerce")
                                sub = sub.sort_values("_rev", ascending=False)
                            for _, r in sub.head(3).iterrows():
                                name = str(r[name_col2])
                                code = str(r[code_col2])
                                if f"{code} {name}" not in up_companies:
                                    up_companies.append(f"{code} {name}")
                    result["upstream_companies"] = up_companies[:5]
                    down_companies = []
                    for kw in downstream_kw[:3]:
                        mask = df_all[ind_col2].astype(str).str.contains(kw, na=False)
                        if mask.any():
                            sub = df_all[mask].copy()
                            if rev_col2:
                                sub["_rev"] = pd.to_numeric(sub[rev_col2], errors="coerce")
                                sub = sub.sort_values("_rev", ascending=False)
                            for _, r in sub.head(3).iterrows():
                                name = str(r[name_col2])
                                code = str(r[code_col2])
                                if f"{code} {name}" not in down_companies:
                                    down_companies.append(f"{code} {name}")
                    result["downstream_companies"] = down_companies[:5]
        except Exception as e:
            result["chain_company_error"] = str(e)

    return result


# ── 报告生成 ──────────────────────────────────────────────────


def _generate_report(
    symbol: str,
    basic: Dict,
    price_ana: Dict,
    fin_ana: Dict,
    industry_pos: Dict,
    chain_ana: Dict,
    div_ana: Dict,
    val_ana: Dict,
) -> str:
    """生成文本报告"""
    lines = []
    lines.append("=" * 66)
    lines.append(f"  单只股票复盘报告 — {symbol}")
    lines.append("=" * 66)
    lines.append(f"  生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")

    # ── 数据时效 ──
    lines.append(f"【数据时效】")
    price_date = price_ana.get("latest_date", "未知")
    lines.append(f"  价格数据截至: {price_date}")
    fin_periods = fin_ana.get("review_periods", [])
    if fin_periods:
        latest_fin = fin_periods[0]
        fin_label = f"{latest_fin[:4]}-{latest_fin[4:6]}-{latest_fin[6:]}" if len(str(latest_fin)) == 8 else str(latest_fin)
        lines.append(f"  财报数据截至: {fin_label}  (最新报告期)")
    div_records = div_ana.get("records", [])
    if div_records:
        lines.append(f"  分红数据截至: {div_records[0]['year']} 年  (最近一次分红)")
    lines.append(f"  行业数据截至: {datetime.now().year - 1} 年报  (东方财富业绩报表)")
    lines.append("")

    name = basic.get("股票简称", basic.get("股票名称", "未知"))
    lines.append(f"【基本信息】")
    lines.append(f"  名称:       {name}")
    lines.append(f"  代码:       {symbol}")
    lines.append(f"  行业:       {basic.get('行业', basic.get('所处行业', '-'))}")
    lines.append(f"  上市日期:   {basic.get('上市时间', basic.get('上市日期', '-'))}")
    lines.append(f"  总市值:     {basic.get('总市值', '-')}")
    lines.append(f"  流通市值:   {basic.get('流通市值', '-')}")
    lines.append("")

    # ── 价格技术面 ──
    if price_ana:
        lines.append(f"【价格与技术面】")
        lp = price_ana.get("latest_price")
        if lp is not None:
            lines.append(f"  最新收盘:   {lp:.2f} 元  ({price_ana.get('latest_date', '-')})")
        hi = price_ana.get("high_1y")
        if hi is not None:
            lines.append(f"  近1年最高:  {hi:.2f}")
        lo = price_ana.get("low_1y")
        if lo is not None:
            lines.append(f"  近1年最低:  {lo:.2f}")
        ret1y = price_ana.get("return_1y")
        if ret1y is not None:
            lines.append(f"  近1年涨跌:  {ret1y:+.1%}")

        ma_items = []
        for ma in [5, 10, 20, 60, 120, 250]:
            val = price_ana.get(f"MA{ma}")
            if val is not None:
                ma_items.append(f"MA{ma}={val:.2f}")
        if ma_items:
            lines.append(f"  均线:       {'  '.join(ma_items)}")

        changes = []
        for d, label in [(5, "5日"), (20, "20日"), (60, "60日")]:
            chg = price_ana.get(f"change_{d}d")
            if chg is not None:
                changes.append(f"{label}:{chg:+.1f}%")
        if changes:
            lines.append(f"  近期涨跌:   {'  '.join(changes)}")

        vol = price_ana.get("volatility_20d")
        if vol is not None:
            lines.append(f"  年化波动率: {vol:.1%}")

        pct_h = price_ana.get("pct_from_high")
        if pct_h is not None:
            lines.append(f"  距区间高点: {pct_h:+.1f}%")
        pct_l = price_ana.get("pct_from_low")
        if pct_l is not None:
            lines.append(f"  距区间低点: {pct_l:+.1f}%")
        lines.append("")

    # ── 财务趋势 ──
    if fin_ana.get("trends"):
        lines.append(f"【财务趋势】")
        periods = fin_ana.get("review_periods", [])
        if periods:
            # 格式化报告期为简短标签
            period_labels = []
            for p in periods:
                p_str = str(p)
                yy = p_str[2:4]
                mmdd = p_str[4:]
                if mmdd == "1231":
                    period_labels.append(f"{yy}年报")
                elif mmdd == "0331":
                    period_labels.append(f"{yy}Q1")
                elif mmdd == "0630":
                    period_labels.append(f"{yy}Q2")
                elif mmdd == "0930":
                    period_labels.append(f"{yy}Q3")
                else:
                    period_labels.append(p_str)
            lines.append(f"  报告期:     {'   '.join(period_labels)}")
            lines.append("")

        trends = fin_ana["trends"]

        roe_data = trends.get("ROE", {})
        if roe_data:
            roe_vals = []
            for p in periods:
                v = roe_data.get(p)
                roe_vals.append(f"{v:>8.1f}%" if v is not None else "        -")
            lines.append(f"  ROE:         {''.join(roe_vals)}")

        eps_data = trends.get("EPS", {})
        if eps_data:
            eps_vals = []
            for p in periods:
                v = eps_data.get(p)
                eps_vals.append(f"{v:>9.2f}" if v is not None else "        -")
            lines.append(f"  EPS:         {''.join(eps_vals)}")

        profit_data = trends.get("net_profit", {})
        if profit_data:
            pf_vals = []
            for p in periods:
                v = profit_data.get(p)
                pf_vals.append(f"{v/1e8:>7.2f}亿" if v is not None else "       -")
            lines.append(f"  净利润:       {''.join(pf_vals)}")

        rev_data = trends.get("revenue", {})
        if rev_data:
            rev_vals = []
            for p in periods:
                v = rev_data.get(p)
                rev_vals.append(f"{v/1e8:>7.2f}亿" if v is not None else "       -")
            lines.append(f"  营业收入:     {''.join(rev_vals)}")

        ded_data = trends.get("deducted_profit", {})
        if ded_data and profit_data:
            ded_vals = []
            for p in periods:
                d = ded_data.get(p)
                n = profit_data.get(p)
                if d and n and n != 0:
                    ded_vals.append(f"{d/n:>8.1%}")
                else:
                    ded_vals.append("        -")
            lines.append(f"  扣非/净利:    {''.join(ded_vals)}")

        rev_g = trends.get("revenue_growth", {})
        if rev_g:
            g_vals = []
            for p in periods:
                v = rev_g.get(p)
                g_vals.append(f"{v:>+9.1f}%" if v is not None else "         -")
            lines.append(f"  营收增速:     {''.join(g_vals)}")

        pf_g = trends.get("profit_growth", {})
        if pf_g:
            g_vals = []
            for p in periods:
                v = pf_g.get(p)
                g_vals.append(f"{v:>+9.1f}%" if v is not None else "         -")
            lines.append(f"  利润增速:     {''.join(g_vals)}")
        lines.append("")

    # ── 估值 ──
    if val_ana:
        lines.append(f"【估值分析】")
        price = val_ana.get("price")
        if price is not None:
            lines.append(f"  当前价格:   {price:.2f} 元")
        pe = val_ana.get("pe_ttm")
        if pe:
            pe_str = f"{pe:.1f}"
            ipe = val_ana.get("pe_vs_industry")
            if ipe:
                pe_str += f"  (行业均值的 {ipe:.0%})"
            lines.append(f"  PE(TTM):    {pe_str}")
        else:
            lines.append(f"  PE(TTM):    亏损或无数据")

        pb = val_ana.get("pb")
        if pb:
            pb_str = f"{pb:.1f}"
            ipb = val_ana.get("pb_vs_industry")
            if ipb:
                pb_str += f"  (行业均值的 {ipb:.0%})"
            lines.append(f"  PB:         {pb_str}")
        else:
            lines.append(f"  PB:         -")

        pct = val_ana.get("price_percentile_1y")
        if pct is not None:
            pos = "高位" if pct > 0.8 else ("中位" if pct > 0.2 else "低位")
            lines.append(f"  1年价格分位: {pct:.0%}  ({pos})")
        lines.append("")

    # ── 产业链分析 ──
    if chain_ana and not chain_ana.get("error"):
        lines.append(f"【产业链分析】")
        lines.append(f"  所属产业:   {chain_ana.get('chain_position', '-')}")
        lines.append(f"  产业链位置: {chain_ana.get('position', '-')}")
        lines.append(f"  细分定位:   {chain_ana.get('chain_type', '-')}")
        upstream = chain_ana.get("upstream", [])
        downstream = chain_ana.get("downstream", [])
        if upstream:
            lines.append(f"  上游行业:   {'、'.join(upstream[:4])}")
        if downstream:
            lines.append(f"  下游行业:   {'、'.join(downstream[:4])}")
        lines.append("")

        # 位置解读
        pos_desc = chain_ana.get("position_desc", "")
        if pos_desc:
            lines.append(f"  位置解读:   {pos_desc}")
            lines.append("")

        # 议价能力
        lines.append(f"  议价能力:   {chain_ana.get('bargain_level', '-')}  (得分 {chain_ana.get('bargain_score', 0)})")
        gm = chain_ana.get("gross_margin")
        nm = chain_ana.get("net_margin")
        cf = chain_ana.get("cashflow_ratio")
        metrics = []
        if gm is not None:
            metrics.append(f"毛利率={gm:.1f}%")
        if nm is not None:
            metrics.append(f"净利率={nm:.1f}%")
        if cf is not None:
            metrics.append(f"现金流/营收={cf:.2f}")
        if metrics:
            lines.append(f"  关键指标:   {'  '.join(metrics)}")
        lines.append("")

        details = chain_ana.get("bargain_details", [])
        for d in details:
            lines.append(f"    → {d}")
        lines.append("")

        # 上下游代表性上市公司
        up_cos = chain_ana.get("upstream_companies", [])
        down_cos = chain_ana.get("downstream_companies", [])
        if up_cos:
            lines.append(f"  上游代表公司:")
            for c in up_cos:
                lines.append(f"      {c}")
        if down_cos:
            lines.append(f"  下游代表公司:")
            for c in down_cos:
                lines.append(f"      {c}")
        if up_cos or down_cos:
            lines.append("")

    # ── 分红 ──
    if div_ana.get("records"):
        lines.append(f"【分红记录】")
        lines.append(f"  分红年数:   {div_ana.get('total_years', 0)} 年")
        lines.append(f"  连续分红:   {div_ana.get('consecutive_years', 0)} 年")
        for rec in div_ana["records"]:
            lines.append(f"  {rec['year']}:       {rec['dividend_per_share']:.3f} 元/股")
        lines.append("")

    # ── 行业地位 ──
    if industry_pos and not industry_pos.get("error"):
        lines.append(f"【行业地位分析】")
        lines.append(f"  所属行业:   {industry_pos.get('industry', '-')}")
        lines.append(f"  同行业公司数: {industry_pos.get('company_count', 0)} 家")
        lines.append("")
        dims = industry_pos.get("dimensions", {})
        if dims:
            lines.append(f"  {'指标':<12} {'数值':<12} {'行业分位':<10} {'评价'}")
            lines.append(f"  {'-'*50}")
            for label, d in dims.items():
                val = d.get("value")
                pct = d.get("pct")
                if pct is None:
                    continue
                if val and abs(val) > 1e8:
                    val_str = f"{val/1e8:.2f}亿"
                elif val:
                    val_str = f"{val:.1f}"
                else:
                    val_str = "-"
                rank_pos = int(pct * industry_pos.get("company_count", 1)) + 1
                total = industry_pos.get("company_count", 1)
                if pct <= 0.15:
                    desc = "★ 顶尖"
                elif pct <= 0.35:
                    desc = "▲ 前列"
                elif pct <= 0.65:
                    desc = "◆ 中等"
                elif pct <= 0.85:
                    desc = "▽ 靠后"
                else:
                    desc = "✗ 垫底"
                lines.append(f"  {label:<12} {val_str:<12} {pct:.0%} (#{rank_pos}/{total})  {desc}")
        lines.append("")
        rating = industry_pos.get("rating", "-")
        composite = industry_pos.get("composite")
        if composite is not None:
            lines.append(f"  综合地位评分: {composite:.0%}  [{rating}]")
        ipe = industry_pos.get("industry_pe_median")
        ipb = industry_pos.get("industry_pb_median")
        iroe = industry_pos.get("industry_roe_median")
        if any([ipe, ipb, iroe]):
            lines.append(f"  行业均值参考:")
            if ipe:
                lines.append(f"    PE 中位数:  {ipe:.1f}")
            if ipb:
                lines.append(f"    PB 中位数:  {ipb:.1f}")
            if iroe:
                lines.append(f"    ROE 中位数: {iroe:.1f}%")
        lines.append("")

    # ── 综合评估 ──
    lines.append(f"【综合评估】")
    score = 0
    total = 0
    assessments = []

    roe_trend = fin_ana.get("trends", {}).get("ROE", {})
    if roe_trend:
        periods = fin_ana.get("review_periods", [])
        annual_roe = [roe_trend.get(p) for p in periods if str(p).endswith("1231") and roe_trend.get(p) is not None]
        total += 1
        if annual_roe and all(r >= 15 for r in annual_roe):
            score += 1
            assessments.append("✓ ROE 连续 > 15%，盈利能力优秀")
        elif annual_roe and all(r >= 10 for r in annual_roe):
            score += 0.5
            assessments.append("○ ROE 连续 > 10%，盈利尚可")
        else:
            assessments.append("✗ ROE 偏低或波动较大")

    pe = val_ana.get("pe_ttm")
    if pe:
        total += 1
        pe_vs = val_ana.get("pe_vs_industry")
        if pe_vs and pe_vs < 0.8:
            score += 1
            assessments.append("✓ PE 显著低于行业均值，估值有吸引力")
        elif pe < 15:
            score += 1
            assessments.append("✓ PE < 15，估值合理")
        elif pe < 25:
            score += 0.5
            assessments.append("○ PE 在 15-25 之间，估值适中")
        else:
            assessments.append("✗ PE 偏高")

    ded_data = fin_ana.get("trends", {}).get("deducted_profit", {})
    profit_data = fin_ana.get("trends", {}).get("net_profit", {})
    if ded_data and profit_data:
        total += 1
        latest_p = fin_ana.get("review_periods", [None])[0]
        d = ded_data.get(latest_p) if latest_p else None
        n = profit_data.get(latest_p) if latest_p else None
        if d and n and n > 0 and d / n > 0.7:
            score += 1
            assessments.append("✓ 扣非/净利润 > 70%，利润质量高")
        elif d and n and n > 0:
            assessments.append(f"○ 扣非/净利润 = {d/n:.0%}")
        else:
            assessments.append("✗ 扣非数据不足")

    if div_ana.get("consecutive_years", 0) >= 3:
        total += 1
        score += 1
        assessments.append("✓ 连续 3+ 年分红，回报稳定")
    elif div_ana.get("records"):
        total += 1
        score += 0.5
        assessments.append("○ 有分红记录")

    pct = val_ana.get("price_percentile_1y")
    if pct is not None:
        total += 1
        if pct < 0.3:
            score += 1
            assessments.append("✓ 价格处于1年低位区间")
        elif pct < 0.7:
            score += 0.5
            assessments.append("○ 价格处于1年中位区间")
        else:
            assessments.append("✗ 价格处于1年高位区间")

    for a in assessments:
        lines.append(f"  {a}")

    if total > 0:
        final_score = score / total
        if final_score >= 0.8:
            grade = "优秀 ★★★"
        elif final_score >= 0.6:
            grade = "良好 ★★"
        elif final_score >= 0.4:
            grade = "一般 ★"
        else:
            grade = "需关注"
        lines.append(f"")
        lines.append(f"  综合得分: {final_score:.0%}  [{grade}]")

    lines.append("")
    lines.append("=" * 66)
    lines.append("  免责声明: 本报告仅供参考，不构成投资建议。")
    lines.append("=" * 66)

    return "\n".join(lines)


# ── 主函数 ──────────────────────────────────────────────────


def review_stock(symbol: str, years: int = 3) -> Dict[str, Any]:
    """
    对单只 A 股进行全面复盘。

    Args:
        symbol: 6位股票代码，如 "000001"
        years:  历史数据回溯年数（默认 3）

    Returns:
        {
            "symbol":  股票代码,
            "text":    文本报告,
            "summary": 一句话总结,
            "data":    {
                "basic":     基本信息,
                "price":     价格分析,
                "financial": 财务趋势,
                "dividend":  分红记录,
                "valuation": 估值分析,
            }
        }
    """
    print(f"\n{'='*60}")
    print(f"  开始复盘: {symbol}")
    print(f"{'='*60}")

    # 1. 基本信息
    print("  [1/5] 获取基本信息...")
    basic = _get_basic_info(symbol)
    name = basic.get("股票简称", basic.get("股票名称", "未知"))
    print(f"    名称: {name}")

    # 2. 价格历史
    print("  [2/5] 获取价格历史...")
    df_price = _get_price_history(symbol, years)
    print(f"    获取 {len(df_price)} 条日线数据")

    # 3. 财务数据
    print("  [3/5] 获取财务数据...")
    df_fin = _get_financial_trends(symbol)
    print(f"    获取 {len(df_fin)} 项财务指标")

    # 4. 分红数据
    print("  [4/5] 获取分红记录...")
    df_div = _get_dividend_history(symbol)
    print(f"    获取 {len(df_div)} 条分红记录")

    # 5. 行业数据
    print("  [5/5] 获取行业对比数据...")
    industry = _get_industry_pe_pb(basic)
    if industry.get("industry_pe"):
        print(f"    行业 PE: {industry['industry_pe']:.1f}, PB: {industry.get('industry_pb', '-')}")

    # 分析
    print("\n  分析中...")
    price_ana = _analyze_price(df_price)
    fin_ana = _analyze_financial(df_fin)
    # ── 行业地位 ──
    industry_pos = _analyze_industry_position(symbol, basic, None, fin_ana)
    chain_ana = _analyze_industry_chain(basic, fin_ana)
    div_ana = _analyze_dividend(df_div)
    val_ana = _analyze_valuation(df_price, df_fin, industry)

    # 生成报告
    report_text = _generate_report(symbol, basic, price_ana, fin_ana, industry_pos, chain_ana, div_ana, val_ana)

    # 一句话总结
    summary_parts = [name, industry_pos.get("rating", "")]
    if val_ana.get("pe_ttm"):
        summary_parts.append(f"PE={val_ana['pe_ttm']:.1f}")
    if val_ana.get("pb"):
        summary_parts.append(f"PB={val_ana['pb']:.1f}")
    if price_ana.get("return_1y") is not None:
        summary_parts.append(f"1年{price_ana['return_1y']:+.1%}")
    summary = " | ".join(summary_parts)

    result = {
        "symbol": symbol,
        "text": report_text,
        "summary": summary,
        "data": {
            "basic": basic,
            "price": price_ana,
            "financial": fin_ana,
            "industry_position": industry_pos,
            "industry_chain": chain_ana,
            "dividend": div_ana,
            "valuation": val_ana,
        },
    }

    return result


# ── 命令行入口 ────────────────────────────────────────────────


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python stock_review.py <股票代码>")
        print("示例: python stock_review.py 000001")
        sys.exit(1)

    symbol = sys.argv[1].strip()
    report = review_stock(symbol)
    print("\n")
    print(report["text"])
