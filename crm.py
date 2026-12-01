#!/usr/bin/env python3
"""谷歌家庭组客户管理系统 - 核心数据引擎与 CLI 工具（纯 Python 标准库）"""

from __future__ import annotations

import argparse
import calendar
import csv
import json
import os
import re
import sys
import tempfile
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = BASE_DIR / "data"
DEFAULT_INBOX_DIR = BASE_DIR / "inbox"

VALID_CYCLES = ("月付", "季付", "年付", "自定义")
CYCLE_ALIASES = {
    "月": "月付",
    "月付": "月付",
    "包月": "月付",
    "monthly": "月付",
    "m": "月付",
    "季": "季付",
    "季付": "季付",
    "包季": "季付",
    "quarterly": "季付",
    "q": "季付",
    "年": "年付",
    "年付": "年付",
    "包年": "年付",
    "yearly": "年付",
    "annual": "年付",
    "y": "年付",
    "自定义": "自定义",
    "custom": "自定义",
}
VALID_STATUSES = ("active", "churned", "paused")

DEFAULT_TEMPLATE = (
    "哈喽{wechat_name}～提醒一下你的谷歌家庭组（{email}）将于 {expire_date} 到期（{days_hint}）。"
    "本次{billing_cycle}续费金额为 {price} 元，需要续费的话直接转我就好，不需要续费也提前说一声哈～"
)

DEFAULT_SETTINGS = {
    "remind_days_before": 3,
    "default_group_capacity": 5,
    "reminder_template": DEFAULT_TEMPLATE,
}

MAX_BACKUPS = 30


def today_date() -> date:
    return date.today()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_date(value: str | date) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    s = str(value).strip()
    if not s:
        raise ValueError("日期不能为空")
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"无效日期格式: {value!r}，请使用 YYYY-MM-DD")


def normalize_cycle(cycle: str | None) -> str:
    raw = (cycle or "月付").strip()
    mapped = CYCLE_ALIASES.get(raw.lower(), CYCLE_ALIASES.get(raw))
    if not mapped or mapped not in VALID_CYCLES:
        raise ValueError(f"无效周期: {cycle!r}，可选值：{', '.join(VALID_CYCLES)}")
    return mapped


def normalize_email(email: str) -> str:
    cleaned = (email or "").strip().lower()
    if not cleaned or "@" not in cleaned:
        raise ValueError(f"无效邮箱地址: {email!r}")
    return cleaned


def format_price(value: float | int) -> str:
    num = float(value)
    if num.is_integer():
        return str(int(num))
    return f"{num:.2f}".rstrip("0").rstrip(".")


def add_months(d: date, months: int) -> date:
    """按自然月递增并钳位月底（如 2026-01-31 + 1 月 -> 2026-02-28）。"""
    total_months = (d.year * 12 + (d.month - 1)) + months
    year, month_idx = divmod(total_months, 12)
    month = month_idx + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def add_cycle(base: date, billing_cycle: str, custom_days: int | None = None, count: int = 1) -> date:
    """根据计费周期顺延指定次数。"""
    cycle = normalize_cycle(billing_cycle)
    if count < 0:
        raise ValueError("顺延次数不能为负数")
    if count == 0:
        return base
    if cycle == "月付":
        return add_months(base, 1 * count)
    if cycle == "季付":
        return add_months(base, 3 * count)
    if cycle == "年付":
        return add_months(base, 12 * count)
    if not custom_days or int(custom_days) <= 0:
        raise ValueError("选择「自定义」周期时，custom_days 必须为正整数")
    return base + timedelta(days=int(custom_days) * count)


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def render_reminder(
    customer: dict[str, Any],
    settings: dict[str, Any],
    ref_date: date | None = None,
    group_name: str = "",
) -> str:
    ref = ref_date or today_date()
    exp = parse_date(customer["expire_date"])
    days_left = (exp - ref).days
    if days_left < 0:
        days_hint = f"已逾期 {-days_left} 天"
    elif days_left == 0:
        days_hint = "今天到期"
    else:
        days_hint = f"还有 {days_left} 天"

    cycle = customer.get("billing_cycle") or "月付"
    if cycle == "自定义" and customer.get("custom_days"):
        cycle_label = f"{customer['custom_days']}天"
    else:
        cycle_label = cycle

    template = settings.get("reminder_template") or DEFAULT_TEMPLATE
    ctx = _SafeFormatDict(
        wechat_name=customer.get("wechat_name") or customer.get("email") or "朋友",
        email=customer.get("email") or "",
        expire_date=exp.isoformat(),
        billing_cycle=cycle_label,
        price=format_price(customer.get("price", 0)),
        days_hint=days_hint,
        source=customer.get("source") or "",
        source_nickname=customer.get("source_nickname") or "",
        family_group=group_name or "",
    )
    return template.format_map(ctx)


def compute_alert_info(
    customer: dict[str, Any],
    remind_days_before: int,
    ref_date: date | None = None,
) -> dict[str, Any]:
    ref = ref_date or today_date()
    status = customer.get("status", "active")
    exp = parse_date(customer["expire_date"])
    days_left = (exp - ref).days

    if status == "churned":
        return {"days_left": days_left, "alert_level": "churned", "alert_label": "已下车", "needs_remind": False}
    if status == "paused":
        return {"days_left": days_left, "alert_level": "paused", "alert_label": "已暂停", "needs_remind": False}

    if days_left < 0:
        return {
            "days_left": days_left,
            "alert_level": "overdue",
            "alert_label": f"已逾期 {-days_left} 天",
            "needs_remind": True,
        }
    if days_left == 0:
        return {
            "days_left": days_left,
            "alert_level": "due_today",
            "alert_label": "今日到期",
            "needs_remind": True,
        }
    if days_left <= remind_days_before:
        return {
            "days_left": days_left,
            "alert_level": "expiring_soon",
            "alert_label": f"剩 {days_left} 天到期",
            "needs_remind": True,
        }
    return {
        "days_left": days_left,
        "alert_level": "normal",
        "alert_label": f"正常（剩 {days_left} 天）",
        "needs_remind": False,
    }


VALID_PLAN_TYPES = ("Ultra", "Pro", "其他")


def normalize_plan_type(plan_type: str | None, fallback_text: str = "") -> str:
    raw = (plan_type or "").strip()
    if raw:
        low = raw.lower()
        if low == "ultra":
            return "Ultra"
        if low == "pro":
            return "Pro"
        if low in ("其他", "other"):
            return "其他"
        raise ValueError(f"无效套餐类型: {plan_type!r}，可选值：{', '.join(VALID_PLAN_TYPES)}")
    txt = fallback_text.lower()
    if "pro" in txt:
        return "Pro"
    if "ultra" in txt:
        return "Ultra"
    return "Ultra"


def _customer_active_period(
    customer: dict[str, Any],
    customer_renewals: list[dict[str, Any]],
) -> tuple[date, date, float]:
    """确定客户当前服务期的 [period_start, period_end) 与当期实付金额。"""
    paid_renewals = [r for r in customer_renewals if r.get("type") != "refund"]
    if paid_renewals:
        latest = paid_renewals[-1]
        rtype = latest.get("type")
        amt = float(latest.get("amount", customer.get("price", 0)))
        if rtype == "initial":
            p_start = parse_date(customer["first_order_date"])
            p_end = parse_date(customer["expire_date"])
            return p_start, p_end, amt
        old_exp = parse_date(latest["old_expire_date"]) if latest.get("old_expire_date") else None
        r_date = parse_date(latest["date"])
        p_start = old_exp if (old_exp and old_exp >= r_date) else r_date
        p_end = parse_date(latest["new_expire_date"])
        return p_start, p_end, amt

    p_start = parse_date(customer.get("last_renewed_date") or customer["first_order_date"])
    p_end = parse_date(customer["expire_date"])
    return p_start, p_end, float(customer.get("price", 0))


def _earned_in_window(p_start: date, p_end: date, p_amt: float, win_start: date, win_end: date) -> float:
    total_days = max(1, (p_end - p_start).days)
    ov_start = max(p_start, win_start)
    ov_end = min(p_end, win_end)
    ov_days = max(0, (ov_end - ov_start).days)
    return p_amt * ov_days / total_days


def compute_group_finance(
    group: dict[str, Any],
    active_customers: list[dict[str, Any]],
    all_group_customer_ids: set[str],
    renewals: list[dict[str, Any]],
    ref_date: date | None = None,
    group_total_revenue: float | None = None,
) -> dict[str, Any]:
    """精算家庭组每日收入进度、当月成本回本节点及意外封号按天退款明细。"""
    ref = ref_date or today_date()
    raw_start = group.get("start_date") or (group.get("created_at") or "")[:10] or ref.isoformat()
    start_dt = parse_date(raw_start)
    plan_type = normalize_plan_type(group.get("plan_type"), f"{group.get('name', '')} {group.get('notes', '')}")
    monthly_cost = round(float(group.get("monthly_cost") or 0.0), 2)

    # 计算包含 ref 的当前计费自然月 [cycle_start, cycle_end)
    if ref < start_dt:
        cs = start_dt
        ce = add_months(start_dt, 1)
        cycles_started = 0
    else:
        k = 0
        while True:
            cs = add_months(start_dt, k)
            ce = add_months(start_dt, k + 1)
            if cs <= ref < ce:
                break
            k += 1
        cycles_started = k + 1
    total_cost_paid = round(monthly_cost * cycles_started, 2)

    cycle_total_days = max(1, (ce - cs).days)
    cycle_elapsed_days = max(0, min(cycle_total_days, (ref - cs).days))
    cycle_remaining_days = max(0, cycle_total_days - cycle_elapsed_days)
    cycle_time_pct = round(cycle_elapsed_days / cycle_total_days * 100, 1)

    # 按客户整理流水
    month_start = date(ref.year, ref.month, 1)
    next_month_start = add_months(month_start, 1)
    ren_by_cust: dict[str, list[dict[str, Any]]] = {}
    cycle_cash_in = 0.0
    month_cash_in = 0.0
    for r in renewals:
        cid = r.get("customer_id") or ""
        if cid in all_group_customer_ids:
            ren_by_cust.setdefault(cid, []).append(r)
            rdate = parse_date(r["date"])
            amt = float(r.get("amount", 0))
            if cs <= rdate < ce:
                cycle_cash_in += amt
            if month_start <= rdate < next_month_start:
                month_cash_in += amt
    cycle_cash_in = round(cycle_cash_in, 2)
    month_cash_in = round(month_cash_in, 2)

    members_breakdown: list[dict[str, Any]] = []
    period_entries: list[tuple[date, date, float]] = []
    active_collected = 0.0
    daily_earned_exact = 0.0
    cycle_earned_exact = 0.0
    month_earned_exact = 0.0
    total_earned_to_date = 0.0
    refund_if_banned_today = 0.0

    for c in active_customers:
        p_start, p_end, p_amt = _customer_active_period(c, ren_by_cust.get(c["id"], []))
        total_days = max(1, (p_end - p_start).days)
        daily_rate = p_amt / total_days
        elapsed_days = max(0, min(total_days, (ref - p_start).days))
        remaining_days = max(0, total_days - elapsed_days)

        earned_total = round(p_amt * elapsed_days / total_days, 2)
        refund = round(p_amt - earned_total, 2)
        c_cycle_earned = _earned_in_window(p_start, p_end, p_amt, cs, ref)
        c_month_earned = _earned_in_window(p_start, p_end, p_amt, month_start, ref)

        active_collected += p_amt
        if p_start <= ref < p_end:
            daily_earned_exact += daily_rate
        cycle_earned_exact += c_cycle_earned
        month_earned_exact += c_month_earned
        total_earned_to_date += earned_total
        refund_if_banned_today += refund
        period_entries.append((p_start, p_end, p_amt))

        members_breakdown.append({
            "customer_id": c["id"],
            "wechat_name": c["wechat_name"],
            "email": c["email"],
            "billing_cycle": c.get("billing_cycle", "月付"),
            "period_start": p_start.isoformat(),
            "period_end": p_end.isoformat(),
            "period_amount": round(p_amt, 2),
            "total_days": total_days,
            "elapsed_days": elapsed_days,
            "remaining_days": remaining_days,
            "daily_rate": round(daily_rate, 2),
            "earned_total": earned_total,
            "cycle_earned": round(c_cycle_earned, 2),
            "refund_if_banned": refund,
            "progress_pct": round(elapsed_days / total_days * 100, 1),
        })

    members_breakdown.sort(key=lambda x: (-x["refund_if_banned"], x["wechat_name"]))

    active_collected = round(active_collected, 2)
    daily_earned_rate = round(daily_earned_exact, 2)
    mrr = round(daily_earned_exact * 30.0, 2)
    steady_monthly_net_profit = round(mrr - monthly_cost, 2)
    cycle_earned_to_date = round(cycle_earned_exact, 2)
    total_earned_to_date = round(total_earned_to_date, 2)
    refund_if_banned_today = round(refund_if_banned_today, 2)
    earned_pct_of_collected = round(total_earned_to_date / active_collected * 100, 1) if active_collected > 0 else 0.0

    if monthly_cost <= 0:
        cost_recovery_pct = 100.0
        cost_gap_to_breakeven = 0.0
        breakeven_status = "zero_cost"
        breakeven_date = cs.isoformat()
        breakeven_days_left = 0
        cycle_max_earned = round(sum(_earned_in_window(ps, pe, pa, cs, ce) for ps, pe, pa in period_entries), 2)
        shortfall = 0.0
    else:
        cost_recovery_pct = round(min(100.0, cycle_earned_to_date / monthly_cost * 100), 1)
        cost_gap_to_breakeven = max(0.0, round(monthly_cost - cycle_earned_to_date, 2))
        breakeven_dt: date | None = None
        for offset in range(cycle_total_days + 1):
            d = cs + timedelta(days=offset)
            earned_d = sum(_earned_in_window(ps, pe, pa, cs, d) for ps, pe, pa in period_entries)
            if earned_d + 1e-9 >= monthly_cost:
                breakeven_dt = d
                break
        cycle_max_earned = round(sum(_earned_in_window(ps, pe, pa, cs, ce) for ps, pe, pa in period_entries), 2)
        if breakeven_dt is not None:
            breakeven_date = breakeven_dt.isoformat()
            if breakeven_dt <= ref:
                breakeven_status = "reached"
                breakeven_days_left = 0
            else:
                breakeven_status = "projected"
                breakeven_days_left = (breakeven_dt - ref).days
            shortfall = 0.0
        else:
            breakeven_status = "insufficient"
            breakeven_date = None
            breakeven_days_left = None
            shortfall = max(0.0, round(monthly_cost - cycle_max_earned, 2))

    net_profit_if_banned_today = round(cycle_earned_to_date - monthly_cost, 2)
    expected_net_profit = steady_monthly_net_profit
    is_breakeven_reached = bool(monthly_cost <= 0 or cycle_earned_to_date + 1e-9 >= monthly_cost)
    total_revenue = round(
        float(group_total_revenue)
        if group_total_revenue is not None
        else sum(float(c.get("total_paid", 0)) for c in active_customers),
        2,
    )
    total_safe_revenue = round(total_revenue - refund_if_banned_today, 2)
    total_net_profit = round(total_safe_revenue - total_cost_paid, 2)

    unit_daily_cost = (monthly_cost / cycle_total_days) if cycle_total_days > 0 else 0.0
    daily_cost_exact = unit_daily_cost if ref >= start_dt else 0.0
    daily_cost_rate = round(daily_cost_exact, 2)
    cycle_cost_to_date = round(monthly_cost * cycle_elapsed_days / cycle_total_days, 2)
    month_overlap_start = max(start_dt, month_start)
    month_overlap_days = max(0, (ref - month_overlap_start).days)
    month_cost_to_date = round(unit_daily_cost * month_overlap_days, 2)
    month_earned_to_date = round(month_earned_exact, 2)
    month_net_profit_to_date = round(month_earned_to_date - month_cost_to_date, 2)
    cycle_net_profit_to_date = round(cycle_earned_to_date - cycle_cost_to_date, 2)
    daily_net_rate = round(daily_earned_rate - daily_cost_rate, 2)

    return {
        "plan_type": plan_type,
        "start_date": start_dt.isoformat(),
        "monthly_cost": monthly_cost,
        "cycles_started": cycles_started,
        "total_cost_paid": total_cost_paid,
        "daily_cost_rate": daily_cost_rate,
        "cycle_cost_to_date": cycle_cost_to_date,
        "month_cost_to_date": month_cost_to_date,
        "month_cash_in": month_cash_in,
        "month_earned_to_date": month_earned_to_date,
        "month_net_profit_to_date": month_net_profit_to_date,
        "cycle_net_profit_to_date": cycle_net_profit_to_date,
        "daily_net_rate": daily_net_rate,
        "cycle_start": cs.isoformat(),
        "cycle_end": ce.isoformat(),
        "cycle_total_days": cycle_total_days,
        "cycle_elapsed_days": cycle_elapsed_days,
        "cycle_remaining_days": cycle_remaining_days,
        "cycle_time_pct": cycle_time_pct,
        "active_collected": active_collected,
        "cycle_cash_in": cycle_cash_in,
        "daily_earned_rate": daily_earned_rate,
        "mrr": mrr,
        "steady_monthly_net_profit": steady_monthly_net_profit,
        "cycle_earned_to_date": cycle_earned_to_date,
        "cycle_max_earned": cycle_max_earned,
        "total_earned_to_date": total_earned_to_date,
        "earned_pct_of_collected": earned_pct_of_collected,
        "cost_recovery_pct": cost_recovery_pct,
        "cost_gap_to_breakeven": cost_gap_to_breakeven,
        "is_breakeven_reached": is_breakeven_reached,
        "breakeven_status": breakeven_status,
        "breakeven_date": breakeven_date,
        "breakeven_days_left": breakeven_days_left,
        "shortfall": shortfall,
        "refund_if_banned_today": refund_if_banned_today,
        "net_profit_if_banned_today": net_profit_if_banned_today,
        "expected_net_profit": expected_net_profit,
        "total_revenue": total_revenue,
        "total_safe_revenue": total_safe_revenue,
        "total_net_profit": total_net_profit,
        "members_breakdown": members_breakdown,
    }


def _empty_db() -> dict[str, Any]:
    return {
        "version": 1,
        "settings": dict(DEFAULT_SETTINGS),
        "family_groups": [],
        "customers": [],
        "renewals": [],
        "processed_inbox": [],
    }


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


class CrmStore:
    """谷歌家庭组客户台账持久化与业务逻辑层。"""

    def __init__(self, data_dir: Path | str | None = None, inbox_dir: Path | str | None = None):
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.inbox_dir = Path(inbox_dir) if inbox_dir else DEFAULT_INBOX_DIR
        self.db_path = self.data_dir / "crm.json"
        self.backups_dir = self.data_dir / "backups"
        self.customers_csv_path = self.data_dir / "customers.csv"
        self.renewals_csv_path = self.data_dir / "renewals.csv"

    def ensure_initialized(self) -> dict[str, Any]:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists():
            db = _empty_db()
            self._save_db(db, create_backup=False)
            return db
        return self.load_db()

    def load_db(self) -> dict[str, Any]:
        if not self.db_path.exists():
            return self.ensure_initialized()
        raw = json.loads(self.db_path.read_text(encoding="utf-8"))
        base = _empty_db()
        base["version"] = raw.get("version", 1)
        settings = dict(DEFAULT_SETTINGS)
        settings.update(raw.get("settings") or {})
        base["settings"] = settings
        base["family_groups"] = list(raw.get("family_groups") or [])
        base["customers"] = list(raw.get("customers") or [])
        base["renewals"] = list(raw.get("renewals") or [])
        base["processed_inbox"] = list(raw.get("processed_inbox") or [])
        return base

    def _create_backup(self) -> None:
        if not self.db_path.exists():
            return
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_file = self.backups_dir / f"crm_{stamp}.json"
        backup_file.write_bytes(self.db_path.read_bytes())
        backups = sorted(self.backups_dir.glob("crm_*.json"), key=lambda p: p.name)
        if len(backups) > MAX_BACKUPS:
            for old in backups[: len(backups) - MAX_BACKUPS]:
                old.unlink(missing_ok=True)

    def _save_db(self, db: dict[str, Any], create_backup: bool = True) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if create_backup:
            self._create_backup()
        payload = json.dumps(db, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_bytes(self.db_path, payload.encode("utf-8"))
        self.export_csv(db)

    def export_csv(self, db: dict[str, Any] | None = None) -> tuple[Path, Path]:
        data = db if db is not None else self.load_db()
        groups_by_id = {g["id"]: g for g in data["family_groups"]}
        customers_by_id = {c["id"]: c for c in data["customers"]}
        remind_days = int(data["settings"].get("remind_days_before", 3))
        ref = today_date()

        # 导出客户表（UTF-8-SIG 带 BOM）
        buf_c = []
        headers_c = [
            "ID", "谷歌邮箱", "客户微信名", "来源", "来源昵称", "所属家庭组",
            "价格(元)", "计费周期", "自定义天数", "初次加单时间", "最近续费日期",
            "到期日期", "剩余天数", "当前状态", "续费次数", "累计实收(元)", "备注",
        ]
        rows_c = [headers_c]
        for c in data["customers"]:
            grp = groups_by_id.get(c.get("family_group_id") or "")
            alert = compute_alert_info(c, remind_days, ref)
            rows_c.append([
                c["id"],
                c["email"],
                c["wechat_name"],
                c.get("source", ""),
                c.get("source_nickname", ""),
                grp["name"] if grp else "",
                format_price(c.get("price", 0)),
                c.get("billing_cycle", "月付"),
                c.get("custom_days") or "",
                c.get("first_order_date", ""),
                c.get("last_renewed_date") or "",
                c.get("expire_date", ""),
                alert["days_left"],
                alert["alert_label"],
                c.get("renewal_count", 0),
                format_price(c.get("total_paid", 0)),
                c.get("notes", ""),
            ])
        self._write_csv_utf8_sig(self.customers_csv_path, rows_c)

        # 导出续费流水表（UTF-8-SIG 带 BOM）
        headers_r = [
            "流水ID", "客户ID", "谷歌邮箱", "客户微信名", "类型", "日期",
            "金额(元)", "周期", "自定义天数", "原到期日", "新到期日", "备注",
        ]
        rows_r = [headers_r]
        for r in data["renewals"]:
            cust = customers_by_id.get(r.get("customer_id") or "")
            rows_r.append([
                r["id"],
                r.get("customer_id", ""),
                cust["email"] if cust else "",
                cust["wechat_name"] if cust else "",
                {"initial": "初次加单", "refund": "退款"}.get(r.get("type"), "续费"),
                r.get("date", ""),
                format_price(r.get("amount", 0)),
                r.get("billing_cycle", ""),
                r.get("custom_days") or "",
                r.get("old_expire_date") or "",
                r.get("new_expire_date") or "",
                r.get("notes", ""),
            ])
        self._write_csv_utf8_sig(self.renewals_csv_path, rows_r)
        return self.customers_csv_path, self.renewals_csv_path

    @staticmethod
    def _write_csv_utf8_sig(path: Path, rows: list[list[Any]]) -> None:
        import io
        sio = io.StringIO()
        writer = csv.writer(sio, lineterminator="\r\n")
        writer.writerows(rows)
        content = sio.getvalue().encode("utf-8-sig")
        _atomic_write_bytes(path, content)

    # ---------- 家庭组管理 ----------

    @staticmethod
    def _find_group(db: dict[str, Any], id_or_name: str) -> dict[str, Any] | None:
        key = (id_or_name or "").strip()
        if not key:
            return None
        for g in db["family_groups"]:
            if g["id"] == key or g["name"] == key:
                return g
        for g in db["family_groups"]:
            if g["name"].lower() == key.lower() or g.get("owner_email", "").lower() == key.lower():
                return g
        return None

    def add_group(
        self,
        name: str,
        owner_email: str = "",
        capacity: int | None = None,
        region: str = "",
        notes: str = "",
        plan_type: str | None = None,
        start_date: str | None = None,
        monthly_cost: float | None = None,
    ) -> dict[str, Any]:
        db = self.load_db()
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("家庭组名称不能为空")
        if any(g["name"].lower() == clean_name.lower() for g in db["family_groups"]):
            raise ValueError(f"家庭组「{clean_name}」已存在")
        cap = int(capacity) if capacity is not None else int(db["settings"].get("default_group_capacity", 5))
        if cap <= 0:
            raise ValueError("席位容量必须大于 0")
        ptype = normalize_plan_type(plan_type, f"{clean_name} {notes or ''}")
        sdate = parse_date(start_date).isoformat() if start_date else today_date().isoformat()
        cost_val = round(float(monthly_cost or 0.0), 2)
        if cost_val < 0:
            raise ValueError("当月成本不能为负数")
        grp = {
            "id": f"grp_{uuid.uuid4().hex[:8]}",
            "name": clean_name,
            "owner_email": (owner_email or "").strip().lower(),
            "capacity": cap,
            "region": (region or "").strip(),
            "notes": (notes or "").strip(),
            "plan_type": ptype,
            "start_date": sdate,
            "monthly_cost": cost_val,
            "created_at": now_iso(),
        }
        db["family_groups"].append(grp)
        self._save_db(db)
        return grp

    def update_group(self, id_or_name: str, **fields: Any) -> dict[str, Any]:
        db = self.load_db()
        grp = self._find_group(db, id_or_name)
        if not grp:
            raise ValueError(f"未找到家庭组：{id_or_name}")
        if "name" in fields and fields["name"] is not None:
            new_name = str(fields["name"]).strip()
            if not new_name:
                raise ValueError("家庭组名称不能为空")
            if any(g["id"] != grp["id"] and g["name"].lower() == new_name.lower() for g in db["family_groups"]):
                raise ValueError(f"家庭组名称「{new_name}」已存在")
            grp["name"] = new_name
        if "owner_email" in fields and fields["owner_email"] is not None:
            grp["owner_email"] = str(fields["owner_email"]).strip().lower()
        if "capacity" in fields and fields["capacity"] is not None:
            cap = int(fields["capacity"])
            if cap <= 0:
                raise ValueError("席位容量必须大于 0")
            grp["capacity"] = cap
        if "region" in fields and fields["region"] is not None:
            grp["region"] = str(fields["region"]).strip()
        if "notes" in fields and fields["notes"] is not None:
            grp["notes"] = str(fields["notes"]).strip()
        if "plan_type" in fields and fields["plan_type"] is not None:
            grp["plan_type"] = normalize_plan_type(str(fields["plan_type"]))
        if "start_date" in fields and fields["start_date"] is not None:
            grp["start_date"] = parse_date(fields["start_date"]).isoformat()
        if "monthly_cost" in fields and fields["monthly_cost"] is not None:
            cost_val = round(float(fields["monthly_cost"]), 2)
            if cost_val < 0:
                raise ValueError("当月成本不能为负数")
            grp["monthly_cost"] = cost_val
        self._save_db(db)
        return grp

    def delete_group(self, id_or_name: str) -> dict[str, Any]:
        db = self.load_db()
        grp = self._find_group(db, id_or_name)
        if not grp:
            raise ValueError(f"未找到家庭组：{id_or_name}")
        in_use = [c for c in db["customers"] if c.get("family_group_id") == grp["id"] and c.get("status") == "active"]
        if in_use:
            raise ValueError(f"家庭组「{grp['name']}」仍有 {len(in_use)} 位在车客户，请先转移或标记下车后再删除")
        for c in db["customers"]:
            if c.get("family_group_id") == grp["id"]:
                c["family_group_id"] = ""
        db["family_groups"] = [g for g in db["family_groups"] if g["id"] != grp["id"]]
        self._save_db(db)
        return grp

    # ---------- 客户管理 ----------

    @staticmethod
    def _find_customer(db: dict[str, Any], id_or_email: str) -> dict[str, Any] | None:
        key = (id_or_email or "").strip()
        if not key:
            return None
        for c in db["customers"]:
            if c["id"] == key:
                return c
        key_lower = key.lower()
        for c in db["customers"]:
            if c["email"].lower() == key_lower:
                return c
        return None

    def _resolve_or_create_group(self, db: dict[str, Any], group_ref: str | None) -> str:
        ref = (group_ref or "").strip()
        if not ref:
            return ""
        grp = self._find_group(db, ref)
        if grp:
            return grp["id"]
        new_grp = {
            "id": f"grp_{uuid.uuid4().hex[:8]}",
            "name": ref,
            "owner_email": "",
            "capacity": int(db["settings"].get("default_group_capacity", 5)),
            "region": "",
            "notes": "自动创建",
            "created_at": now_iso(),
        }
        db["family_groups"].append(new_grp)
        return new_grp["id"]

    def add_customer(
        self,
        email: str,
        wechat_name: str,
        price: float,
        source: str = "",
        source_nickname: str = "",
        family_group: str = "",
        billing_cycle: str = "月付",
        custom_days: int | None = None,
        first_order_date: str | None = None,
        expire_date: str | None = None,
        renewal_count: int = 0,
        total_paid: float | None = None,
        status: str = "active",
        notes: str = "",
        force: bool = False,
    ) -> dict[str, Any]:
        db = self.load_db()
        clean_email = normalize_email(email)
        clean_wechat = (wechat_name or "").strip()
        if not clean_wechat:
            raise ValueError("客户微信名不能为空")

        if not force:
            existing = next((c for c in db["customers"] if c["email"].lower() == clean_email), None)
            if existing:
                raise ValueError(f"邮箱 {clean_email} 已存在（客户：{existing['wechat_name']}，ID：{existing['id']}）")

        cycle = normalize_cycle(billing_cycle)
        cdays = int(custom_days) if custom_days not in (None, "") else None
        if cycle == "自定义" and (not cdays or cdays <= 0):
            raise ValueError("自定义周期必须指定大于 0 的天数")
        if cycle != "自定义":
            cdays = None

        price_val = round(float(price), 2)
        if price_val < 0:
            raise ValueError("价格不能为负数")

        rcount = max(0, int(renewal_count or 0))
        first_dt = parse_date(first_order_date) if first_order_date else today_date()
        if expire_date:
            exp_dt = parse_date(expire_date)
        else:
            exp_dt = add_cycle(first_dt, cycle, cdays, count=1 + rcount)

        if status not in VALID_STATUSES:
            raise ValueError(f"无效状态: {status!r}")

        if total_paid is not None and str(total_paid).strip() != "":
            paid_val = round(float(total_paid), 2)
        else:
            paid_val = round(price_val * (1 + rcount), 2)

        group_id = self._resolve_or_create_group(db, family_group)
        ts = now_iso()
        cust = {
            "id": f"cust_{uuid.uuid4().hex[:8]}",
            "email": clean_email,
            "wechat_name": clean_wechat,
            "source": (source or "").strip(),
            "source_nickname": (source_nickname or "").strip(),
            "family_group_id": group_id,
            "price": price_val,
            "billing_cycle": cycle,
            "custom_days": cdays,
            "first_order_date": first_dt.isoformat(),
            "last_renewed_date": None,
            "expire_date": exp_dt.isoformat(),
            "renewal_count": rcount,
            "total_paid": paid_val,
            "status": status,
            "notes": (notes or "").strip(),
            "created_at": ts,
            "updated_at": ts,
        }
        db["customers"].append(cust)
        db["renewals"].append({
            "id": f"ren_{uuid.uuid4().hex[:8]}",
            "customer_id": cust["id"],
            "type": "initial",
            "date": first_dt.isoformat(),
            "amount": price_val,
            "billing_cycle": cycle,
            "custom_days": cdays,
            "old_expire_date": None,
            "new_expire_date": exp_dt.isoformat(),
            "notes": (notes or "").strip() or "初次加单",
        })
        self._save_db(db)
        return cust

    def update_customer(self, id_or_email: str, **fields: Any) -> dict[str, Any]:
        db = self.load_db()
        cust = self._find_customer(db, id_or_email)
        if not cust:
            raise ValueError(f"未找到客户：{id_or_email}")

        old_price = cust.get("price", 0)

        if "email" in fields and fields["email"] is not None:
            new_email = normalize_email(fields["email"])
            if any(c["id"] != cust["id"] and c["email"].lower() == new_email for c in db["customers"]):
                raise ValueError(f"邮箱 {new_email} 已被其他客户占用")
            cust["email"] = new_email

        if "wechat_name" in fields and fields["wechat_name"] is not None:
            w = str(fields["wechat_name"]).strip()
            if not w:
                raise ValueError("客户微信名不能为空")
            cust["wechat_name"] = w

        for str_key in ("source", "source_nickname", "notes"):
            if str_key in fields and fields[str_key] is not None:
                cust[str_key] = str(fields[str_key]).strip()

        if "family_group" in fields and fields["family_group"] is not None:
            cust["family_group_id"] = self._resolve_or_create_group(db, str(fields["family_group"]))
        elif "family_group_id" in fields and fields["family_group_id"] is not None:
            ref = str(fields["family_group_id"]).strip()
            cust["family_group_id"] = self._resolve_or_create_group(db, ref) if ref else ""

        if "price" in fields and fields["price"] is not None:
            p = round(float(fields["price"]), 2)
            if p < 0:
                raise ValueError("价格不能为负数")
            cust["price"] = p

        if "billing_cycle" in fields and fields["billing_cycle"] is not None:
            cust["billing_cycle"] = normalize_cycle(fields["billing_cycle"])

        if "custom_days" in fields:
            cd = fields["custom_days"]
            if cust["billing_cycle"] == "自定义":
                if not cd or int(cd) <= 0:
                    raise ValueError("自定义周期必须指定大于 0 的天数")
                cust["custom_days"] = int(cd)
            else:
                cust["custom_days"] = None
        elif cust["billing_cycle"] == "自定义" and not cust.get("custom_days"):
            raise ValueError("自定义周期必须指定大于 0 的天数")

        if "first_order_date" in fields and fields["first_order_date"] is not None:
            cust["first_order_date"] = parse_date(fields["first_order_date"]).isoformat()

        if "expire_date" in fields and fields["expire_date"] is not None:
            cust["expire_date"] = parse_date(fields["expire_date"]).isoformat()

        if "renewal_count" in fields and fields["renewal_count"] is not None:
            cust["renewal_count"] = max(0, int(fields["renewal_count"]))

        if "total_paid" in fields and fields["total_paid"] is not None:
            cust["total_paid"] = round(float(fields["total_paid"]), 2)

        if "status" in fields and fields["status"] is not None:
            st = str(fields["status"]).strip()
            if st not in VALID_STATUSES:
                raise ValueError(f"无效状态: {st!r}")
            cust["status"] = st

        if cust.get("renewal_count", 0) == 0:
            if (
                "price" in fields
                and fields["price"] is not None
                and fields.get("total_paid") is None
                and cust.get("total_paid") == old_price
            ):
                cust["total_paid"] = cust["price"]

            initial_records = [
                r for r in db["renewals"]
                if r.get("customer_id") == cust["id"] and r.get("type") == "initial"
            ]
            if len(initial_records) == 1:
                init_rec = initial_records[0]
                init_rec["amount"] = cust["price"]
                init_rec["date"] = cust["first_order_date"]
                init_rec["billing_cycle"] = cust["billing_cycle"]
                init_rec["custom_days"] = cust.get("custom_days")
                init_rec["new_expire_date"] = cust["expire_date"]

        cust["updated_at"] = now_iso()
        self._save_db(db)
        return cust

    def renew_customer(
        self,
        id_or_email: str,
        price: float | None = None,
        billing_cycle: str | None = None,
        custom_days: int | None = None,
        renew_date: str | None = None,
        new_expire_date: str | None = None,
        base_mode: str = "auto",
        notes: str = "",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        db = self.load_db()
        cust = self._find_customer(db, id_or_email)
        if not cust:
            raise ValueError(f"未找到客户：{id_or_email}")

        rdate = parse_date(renew_date) if renew_date else today_date()
        amount = round(float(price), 2) if price is not None else float(cust["price"])
        if amount < 0:
            raise ValueError("续费金额不能为负数")

        cycle = normalize_cycle(billing_cycle) if billing_cycle else cust["billing_cycle"]
        cdays = int(custom_days) if custom_days is not None else cust.get("custom_days")
        if cycle == "自定义":
            if not cdays or cdays <= 0:
                raise ValueError("自定义周期必须指定大于 0 的天数")
        else:
            cdays = None

        old_exp = parse_date(cust["expire_date"])
        if new_expire_date:
            next_exp = parse_date(new_expire_date)
        else:
            if base_mode == "auto":
                base_dt = old_exp if old_exp >= rdate else rdate
            elif base_mode == "expire":
                base_dt = old_exp
            elif base_mode == "today":
                base_dt = rdate
            else:
                raise ValueError(f"无效 base_mode: {base_mode!r}，可选 auto/expire/today")
            next_exp = add_cycle(base_dt, cycle, cdays, count=1)

        cust["renewal_count"] = int(cust.get("renewal_count", 0)) + 1
        cust["last_renewed_date"] = rdate.isoformat()
        cust["total_paid"] = round(float(cust.get("total_paid", 0)) + amount, 2)
        cust["price"] = amount
        cust["billing_cycle"] = cycle
        cust["custom_days"] = cdays
        cust["expire_date"] = next_exp.isoformat()
        cust["status"] = "active"
        cust["updated_at"] = now_iso()

        ren_record = {
            "id": f"ren_{uuid.uuid4().hex[:8]}",
            "customer_id": cust["id"],
            "type": "renewal",
            "date": rdate.isoformat(),
            "amount": amount,
            "billing_cycle": cycle,
            "custom_days": cdays,
            "old_expire_date": old_exp.isoformat(),
            "new_expire_date": next_exp.isoformat(),
            "notes": (notes or "").strip(),
        }
        db["renewals"].append(ren_record)
        self._save_db(db)
        return cust, ren_record

    def churn_customer(self, id_or_email: str, notes: str | None = None) -> dict[str, Any]:
        db = self.load_db()
        cust = self._find_customer(db, id_or_email)
        if not cust:
            raise ValueError(f"未找到客户：{id_or_email}")
        cust["status"] = "churned"
        if notes is not None and str(notes).strip():
            extra = str(notes).strip()
            cust["notes"] = f"{cust['notes']}；{extra}".strip("；") if cust.get("notes") else extra
        cust["updated_at"] = now_iso()
        self._save_db(db)
        return cust

    def delete_customer(self, id_or_email: str) -> dict[str, Any]:
        db = self.load_db()
        cust = self._find_customer(db, id_or_email)
        if not cust:
            raise ValueError(f"未找到客户：{id_or_email}")
        db["customers"] = [c for c in db["customers"] if c["id"] != cust["id"]]
        db["renewals"] = [r for r in db["renewals"] if r.get("customer_id") != cust["id"]]
        self._save_db(db)
        return cust

    def batch_import(self, records: list[dict[str, Any]], on_duplicate: str = "skip") -> dict[str, Any]:
        if on_duplicate not in ("skip", "update"):
            raise ValueError("on_duplicate 仅支持 skip 或 update")
        if not isinstance(records, list):
            raise ValueError("批量导入数据必须是 JSON 数组")

        added = 0
        updated = 0
        skipped = 0
        errors: list[dict[str, Any]] = []

        for idx, item in enumerate(records):
            if not isinstance(item, dict):
                errors.append({"index": idx, "error": "条目不是对象"})
                continue
            try:
                raw_email = item.get("email") or item.get("谷歌邮箱") or ""
                clean_email = normalize_email(raw_email)
                wechat_name = item.get("wechat_name") or item.get("客户微信名") or item.get("wechat") or ""
                price = item.get("price") if item.get("price") is not None else item.get("价格")
                if price is None:
                    raise ValueError("缺少 price 字段")
                source = item.get("source") or item.get("来源") or ""
                source_nick = item.get("source_nickname") or item.get("来源昵称") or item.get("source_nick") or ""
                group_name = item.get("family_group") or item.get("family_group_id") or item.get("家庭组") or ""
                cycle = item.get("billing_cycle") or item.get("cycle") or item.get("周期") or "月付"
                cdays = item.get("custom_days") or item.get("自定义天数")
                first_date = item.get("first_order_date") or item.get("初次加单时间")
                exp_date = item.get("expire_date") or item.get("到期日期")
                rcount = item.get("renewal_count") if item.get("renewal_count") is not None else item.get("续费次数", 0)
                tpaid = item.get("total_paid") if item.get("total_paid") is not None else item.get("累计实收")
                status = item.get("status") or "active"
                notes = item.get("notes") or item.get("备注") or ""

                db = self.load_db()
                existing = self._find_customer(db, clean_email)
                if existing:
                    if on_duplicate == "skip":
                        skipped += 1
                        continue
                    self.update_customer(
                        existing["id"],
                        wechat_name=wechat_name or existing["wechat_name"],
                        source=source,
                        source_nickname=source_nick,
                        family_group=group_name,
                        price=price,
                        billing_cycle=cycle,
                        custom_days=cdays,
                        first_order_date=first_date,
                        expire_date=exp_date,
                        renewal_count=rcount,
                        total_paid=tpaid,
                        status=status,
                        notes=notes,
                    )
                    updated += 1
                else:
                    self.add_customer(
                        email=clean_email,
                        wechat_name=wechat_name,
                        price=float(price),
                        source=source,
                        source_nickname=source_nick,
                        family_group=group_name,
                        billing_cycle=cycle,
                        custom_days=cdays,
                        first_order_date=first_date,
                        expire_date=exp_date,
                        renewal_count=int(rcount or 0),
                        total_paid=float(tpaid) if tpaid not in (None, "") else None,
                        status=status,
                        notes=notes,
                    )
                    added += 1
            except Exception as exc:
                errors.append({"index": idx, "email": item.get("email", ""), "error": str(exc)})

        return {"added": added, "updated": updated, "skipped": skipped, "errors": errors}

    # ---------- 设置 ----------

    def update_settings(
        self,
        remind_days_before: int | None = None,
        default_group_capacity: int | None = None,
        reminder_template: str | None = None,
    ) -> dict[str, Any]:
        db = self.load_db()
        if remind_days_before is not None:
            days = int(remind_days_before)
            if days < 0:
                raise ValueError("提醒天数不能为负数")
            db["settings"]["remind_days_before"] = days
        if default_group_capacity is not None:
            cap = int(default_group_capacity)
            if cap <= 0:
                raise ValueError("默认席位数必须大于 0")
            db["settings"]["default_group_capacity"] = cap
        if reminder_template is not None:
            tpl = str(reminder_template).strip()
            if not tpl:
                raise ValueError("提醒模板不能为空")
            db["settings"]["reminder_template"] = tpl
        self._save_db(db)
        return db["settings"]

    # ---------- 视图与查询 ----------

    def get_enriched_state(self, ref_date: date | None = None, remind_days_override: int | None = None) -> dict[str, Any]:
        db = self.load_db()
        ref = ref_date or today_date()
        remind_days = (
            int(remind_days_override)
            if remind_days_override is not None
            else int(db["settings"].get("remind_days_before", 3))
        )
        groups_by_id = {g["id"]: g for g in db["family_groups"]}

        # 统计每个家庭组的在车成员与精算财务
        group_active_customers: dict[str, list[dict[str, Any]]] = {g["id"]: [] for g in db["family_groups"]}
        group_all_cust_ids: dict[str, set[str]] = {g["id"]: set() for g in db["family_groups"]}
        group_total_rev: dict[str, float] = {g["id"]: 0.0 for g in db["family_groups"]}
        for c in db["customers"]:
            gid = c.get("family_group_id") or ""
            if gid in group_all_cust_ids:
                group_all_cust_ids[gid].add(c["id"])
                group_total_rev[gid] += float(c.get("total_paid", 0))
                if c.get("status") == "active":
                    group_active_customers[gid].append(c)

        enriched_groups = []
        for g in db["family_groups"]:
            g_active = group_active_customers.get(g["id"], [])
            used = len(g_active)
            cap = int(g.get("capacity", 5))
            fin = compute_group_finance(
                g,
                g_active,
                group_all_cust_ids.get(g["id"], set()),
                db["renewals"],
                ref_date=ref,
                group_total_revenue=group_total_rev.get(g["id"], 0.0),
            )
            enriched_groups.append({
                **g,
                "plan_type": fin["plan_type"],
                "start_date": fin["start_date"],
                "monthly_cost": fin["monthly_cost"],
                "used_seats": used,
                "free_seats": max(0, cap - used),
                "finance": fin,
            })

        def _sum_finance(items: list[dict[str, Any]]) -> dict[str, Any]:
            m_cost = round(sum(x["finance"]["monthly_cost"] for x in items), 2)
            a_coll = round(sum(x["finance"]["active_collected"] for x in items), 2)
            c_cash = round(sum(x["finance"]["cycle_cash_in"] for x in items), 2)
            d_rate = round(sum(x["finance"]["daily_earned_rate"] for x in items), 2)
            c_earn = round(sum(x["finance"]["cycle_earned_to_date"] for x in items), 2)
            t_earn = round(sum(x["finance"]["total_earned_to_date"] for x in items), 2)
            refund = round(sum(x["finance"]["refund_if_banned_today"] for x in items), 2)
            month_start = date(ref.year, ref.month, 1)
            d_cost = round(
                sum(
                    x["finance"]["monthly_cost"] / max(1, x["finance"]["cycle_total_days"])
                    for x in items
                    if parse_date(x["finance"]["start_date"]) <= ref
                ),
                2,
            )
            c_cost = round(sum(x["finance"]["cycle_cost_to_date"] for x in items), 2)
            mo_cost = round(
                sum(
                    (x["finance"]["monthly_cost"] / max(1, x["finance"]["cycle_total_days"]))
                    * max(0, (ref - max(parse_date(x["finance"]["start_date"]), month_start)).days)
                    for x in items
                ),
                2,
            )
            mo_cash = round(sum(x["finance"]["month_cash_in"] for x in items), 2)
            mo_earn = round(sum(x["finance"]["month_earned_to_date"] for x in items), 2)
            mrr_total = round(sum(x["finance"]["mrr"] for x in items), 2)
            steady_net = round(mrr_total - m_cost, 2)
            recovery_pct = round(min(100.0, c_earn / m_cost * 100), 1) if m_cost > 0 else 100.0
            cost_gap = max(0.0, round(m_cost - c_earn, 2))
            be_reached = bool(m_cost <= 0 or c_earn + 1e-9 >= m_cost)
            total_cost_paid = round(sum(x["finance"]["total_cost_paid"] for x in items), 2)
            total_rev_sum = round(sum(x["finance"]["total_revenue"] for x in items), 2)
            total_safe_sum = round(sum(x["finance"]["total_safe_revenue"] for x in items), 2)
            total_net_sum = round(total_safe_sum - total_cost_paid, 2)
            return {
                "group_count": len(items),
                "monthly_cost": m_cost,
                "total_cost_paid": total_cost_paid,
                "total_revenue": total_rev_sum,
                "total_safe_revenue": total_safe_sum,
                "total_net_profit": total_net_sum,
                "daily_cost_rate": d_cost,
                "cycle_cost_to_date": c_cost,
                "month_cost_to_date": mo_cost,
                "month_cash_in": mo_cash,
                "month_earned_to_date": mo_earn,
                "month_net_profit_to_date": round(mo_earn - mo_cost, 2),
                "cycle_net_profit_to_date": round(c_earn - c_cost, 2),
                "month_cash_profit_vs_full_cost": round(mo_cash - m_cost, 2),
                "month_cash_profit_to_date": round(mo_cash - mo_cost, 2),
                "daily_net_rate": round(d_rate - d_cost, 2),
                "active_collected": a_coll,
                "cycle_cash_in": c_cash,
                "daily_earned_rate": d_rate,
                "mrr": mrr_total,
                "steady_monthly_net_profit": steady_net,
                "cycle_earned_to_date": c_earn,
                "cost_recovery_pct": recovery_pct,
                "cost_gap_to_breakeven": cost_gap,
                "is_breakeven_reached": be_reached,
                "total_earned_to_date": t_earn,
                "refund_if_banned_today": refund,
                "net_profit_if_banned_today": round(c_earn - m_cost, 2),
                "expected_net_profit": steady_net,
            }

        finance_summary = {
            "all": _sum_finance(enriched_groups),
            "ultra_only": _sum_finance([g for g in enriched_groups if g["plan_type"] == "Ultra"]),
            "pro_only": _sum_finance([g for g in enriched_groups if g["plan_type"] == "Pro"]),
        }

        enriched_customers = []
        for c in db["customers"]:
            gid = c.get("family_group_id") or ""
            grp = groups_by_id.get(gid)
            grp_name = grp["name"] if grp else ""
            alert = compute_alert_info(c, remind_days, ref)
            reminder_text = render_reminder(c, db["settings"], ref, grp_name)
            enriched_customers.append({
                **c,
                "family_group_name": grp_name,
                **alert,
                "reminder_text": reminder_text,
            })

        # 按到期时间升序，下车沉底
        enriched_customers.sort(key=lambda x: (1 if x["status"] != "active" else 0, x["days_left"], x["email"]))

        month_prefix = ref.strftime("%Y-%m")
        month_revenue = round(
            sum(float(r.get("amount", 0)) for r in db["renewals"] if str(r.get("date", "")).startswith(month_prefix)),
            2,
        )
        total_revenue = round(sum(float(c.get("total_paid", 0)) for c in db["customers"]), 2)
        total_safe_revenue = round(total_revenue - finance_summary["all"]["refund_if_banned_today"], 2)
        total_cost_paid = finance_summary["all"]["total_cost_paid"]
        total_net_profit = round(total_safe_revenue - total_cost_paid, 2)
        next_30d_expected = round(
            sum(
                float(c.get("price", 0))
                for c in enriched_customers
                if c["status"] == "active" and c["days_left"] <= 30
            ),
            2,
        )

        active_customers = [c for c in enriched_customers if c["status"] == "active"]
        total_cap = sum(int(g.get("capacity", 5)) for g in db["family_groups"])
        total_used = sum(g["used_seats"] for g in enriched_groups)
        remind_items = [c for c in enriched_customers if c["needs_remind"]]

        stats = {
            "active_count": len(active_customers),
            "churned_count": sum(1 for c in enriched_customers if c["status"] == "churned"),
            "paused_count": sum(1 for c in enriched_customers if c["status"] == "paused"),
            "total_customers": len(enriched_customers),
            "group_count": len(enriched_groups),
            "total_capacity": total_cap,
            "used_seats": total_used,
            "free_seats": max(0, total_cap - total_used),
            "unassigned_active_count": sum(1 for c in active_customers if not c.get("family_group_id")),
            "remind_count": len(remind_items),
            "overdue_count": sum(1 for c in remind_items if c["alert_level"] == "overdue"),
            "due_today_count": sum(1 for c in remind_items if c["alert_level"] == "due_today"),
            "expiring_soon_count": sum(1 for c in remind_items if c["alert_level"] == "expiring_soon"),
            "month_revenue": month_revenue,
            "month_cost_to_date": finance_summary["all"]["month_cost_to_date"],
            "month_earned_to_date": finance_summary["all"]["month_earned_to_date"],
            "month_net_profit_to_date": finance_summary["all"]["month_net_profit_to_date"],
            "month_cash_profit_vs_full_cost": round(month_revenue - finance_summary["all"]["monthly_cost"], 2),
            "month_cash_profit_to_date": round(month_revenue - finance_summary["all"]["month_cost_to_date"], 2),
            "mrr": finance_summary["all"]["mrr"],
            "monthly_cost": finance_summary["all"]["monthly_cost"],
            "steady_monthly_net_profit": finance_summary["all"]["steady_monthly_net_profit"],
            "daily_net_rate": finance_summary["all"]["daily_net_rate"],
            "cycle_earned_to_date": finance_summary["all"]["cycle_earned_to_date"],
            "cost_recovery_pct": finance_summary["all"]["cost_recovery_pct"],
            "cost_gap_to_breakeven": finance_summary["all"]["cost_gap_to_breakeven"],
            "is_breakeven_reached": finance_summary["all"]["is_breakeven_reached"],
            "refund_if_banned_today": finance_summary["all"]["refund_if_banned_today"],
            "net_profit_if_banned_today": finance_summary["all"]["net_profit_if_banned_today"],
            "next_30d_expected_revenue": next_30d_expected,
            "total_revenue": total_revenue,
            "total_safe_revenue": total_safe_revenue,
            "total_cost_paid": total_cost_paid,
            "total_net_profit": total_net_profit,
        }

        customers_by_id = {c["id"]: c for c in enriched_customers}
        enriched_renewals = []
        for r in reversed(db["renewals"]):
            cust = customers_by_id.get(r.get("customer_id") or "")
            enriched_renewals.append({
                **r,
                "email": cust["email"] if cust else "",
                "wechat_name": cust["wechat_name"] if cust else "",
            })

        return {
            "version": db["version"],
            "today": ref.isoformat(),
            "settings": db["settings"],
            "stats": stats,
            "finance_summary": finance_summary,
            "family_groups": enriched_groups,
            "customers": enriched_customers,
            "renewals": enriched_renewals,
            "inbox_files": self.list_inbox(db),
        }

    def get_reminders(self, days: int | None = None, ref_date: date | None = None) -> list[dict[str, Any]]:
        state = self.get_enriched_state(ref_date=ref_date, remind_days_override=days)
        return [c for c in state["customers"] if c["needs_remind"]]

    # ---------- 收件箱管理 ----------

    def list_inbox(self, db: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        data = db if db is not None else self.load_db()
        done_set = set(data.get("processed_inbox") or [])
        if not self.inbox_dir.exists():
            return []
        files = []
        for p in sorted(self.inbox_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file() and p.suffix.lower() in (".md", ".txt", ".json") and not p.name.startswith("."):
                stat = p.stat()
                files.append({
                    "filename": p.name,
                    "size": stat.st_size,
                    "mtime": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    "done": p.name in done_set,
                })
        return files

    def read_inbox_file(self, filename: str) -> str:
        safe_name = Path(filename).name
        if safe_name != filename or safe_name.startswith("."):
            raise ValueError("非法文件名")
        target = (self.inbox_dir / safe_name).resolve()
        if target.parent != self.inbox_dir.resolve() or not target.is_file():
            raise FileNotFoundError(f"收件箱文件不存在：{safe_name}")
        return target.read_text(encoding="utf-8", errors="replace")

    def mark_inbox_done(self, filename: str, done: bool = True) -> list[str]:
        safe_name = Path(filename).name
        if safe_name != filename:
            raise ValueError("非法文件名")
        db = self.load_db()
        processed = list(db.get("processed_inbox") or [])
        if done and safe_name not in processed:
            processed.append(safe_name)
        elif not done and safe_name in processed:
            processed.remove(safe_name)
        db["processed_inbox"] = processed
        self._save_db(db)
        return processed


# ---------- 演示数据生成 ----------

def seed_demo_data(store: CrmStore, force: bool = False) -> dict[str, int]:
    """写入一套日期动态对齐今日的脱敏演示数据（用于预览与截图）。"""
    db = store.ensure_initialized()
    if db["family_groups"] or db["customers"]:
        if not force:
            raise ValueError("当前数据目录已有数据；如需覆盖写入演示数据，请传入 --force")
        store._save_db(_empty_db(), create_backup=False)

    ref = today_date()

    def d_offset(days: int) -> str:
        return (ref + timedelta(days=days)).isoformat()

    # 4 个演示家庭组（2 Ultra + 2 Pro）
    store.add_group(
        "ultra-us-01",
        owner_email="owner.ultra1@example.com",
        capacity=5,
        region="美区",
        plan_type="Ultra",
        start_date=d_offset(-22),
        monthly_cost=400,
        notes="主力 Ultra 满员车",
    )
    store.add_group(
        "ultra-us-02",
        owner_email="owner.ultra2@example.com",
        capacity=5,
        region="美区",
        plan_type="Ultra",
        start_date=d_offset(-10),
        monthly_cost=400,
        notes="二号车，尚余 1 个空位",
    )
    store.add_group(
        "pro-jp-01",
        owner_email="owner.pro1@example.com",
        capacity=5,
        region="日区",
        plan_type="Pro",
        start_date=d_offset(-18),
        monthly_cost=30,
        notes="日区 Pro 稳定老车",
    )
    store.add_group(
        "pro-us-02",
        owner_email="owner.pro2@example.com",
        capacity=5,
        region="美区",
        plan_type="Pro",
        start_date=d_offset(-5),
        monthly_cost=30,
        notes="新开 Pro 车次",
    )

    # 演示在车客户（14 位，覆盖逾期/今日到期/即将到期/月付/季付/年付）
    demo_customers = [
        # ultra-us-01 (5/5 满员，月成本 400，早已覆盖成本)
        ("alice.chen@example.com", "阿明", "小红书", "momo_ai", "ultra-us-01", 268, "月付", -45, None, None, "主力开发常用"),
        ("bob.lin@example.com", "小周同学", "闲鱼", "闲鱼号_921", "ultra-us-01", 259, "月付", -28, d_offset(2), None, "老客优惠价"),
        ("kevin.wu@example.com", "凯文", "X/Twitter", "@kevin_dev", "ultra-us-01", 699, "季付", -20, None, None, "季付优惠"),
        ("linxia@example.com", "林夏", "微信群", "AI探索营", "ultra-us-01", 279, "月付", -32, d_offset(-1), None, "已到期提醒一次"),
        ("dabai.zhao@example.com", "大白", "老客推荐", "凯文推荐", "ultra-us-01", 279, "月付", -15, None, None, "稳定自用"),
        # ultra-us-02 (4/5 占4留1)
        ("chenmo@example.com", "陈默", "小红书", "chenmo_ux", "ultra-us-02", 289, "月付", -12, None, None, ""),
        ("soda.water@example.com", "苏打水", "闲鱼", "数码玩家A", "ultra-us-02", 289, "月付", -9, None, None, ""),
        ("mili.li@example.com", "米粒", "微信群", "独立开发群", "ultra-us-02", 699, "季付", -7, None, None, "季付预收款（防虚高演示）"),
        ("laowu.dev@example.com", "老吴", "X/Twitter", "@laowu_ops", "ultra-us-02", 289, "月付", -30, d_offset(0), None, "今日到期待续费"),
        # pro-jp-01 (3/5)
        ("ajie.huang@example.com", "阿杰", "闲鱼", "ajie_99", "pro-jp-01", 35, "月付", -27, d_offset(3), None, "3天内到期"),
        ("tomato.egg@example.com", "番茄炒蛋", "小红书", "xhs_tomato", "pro-jp-01", 95, "季付", -16, None, None, ""),
        ("orange.cat@example.com", "小橘子", "老客推荐", "阿杰推荐", "pro-jp-01", 320, "年付", -14, None, None, "年付 VIP"),
        # pro-us-02 (2/5)
        ("cube.sugar@example.com", "方糖", "闲鱼", "cube88", "pro-us-02", 35, "月付", -5, None, None, ""),
        ("star.river@example.com", "星河", "微信群", "出海工具群", "pro-us-02", 35, "月付", -3, None, None, ""),
    ]

    for email, wechat, source, snick, grp, price, cycle, first_off, exp_override, renew_at, notes in demo_customers:
        store.add_customer(
            email=email,
            wechat_name=wechat,
            price=price,
            source=source,
            source_nickname=snick,
            family_group=grp,
            billing_cycle=cycle,
            first_order_date=d_offset(first_off),
            expire_date=exp_override,
            notes=notes,
        )

    # 给主力老客户增加 1 条真实续费流水
    store.renew_customer(
        "alice.chen@example.com",
        price=268,
        billing_cycle="月付",
        renew_date=d_offset(-15),
        notes="次月按时微信转账续费",
    )

    # 增加 1 位已退费下车的风控客户，展示负金额退款流水与安全落袋扣减逻辑
    refund_cust = store.add_customer(
        email="demo.refund@example.com",
        wechat_name="小林(已退款)",
        price=249,
        source="小红书",
        source_nickname="xiaolin_test",
        family_group="ultra-us-02",
        billing_cycle="月付",
        first_order_date=d_offset(-6),
        expire_date=d_offset(24),
        notes="尝鲜体验",
    )
    db = store.load_db()
    for c in db["customers"]:
        if c["id"] == refund_cust["id"]:
            c["status"] = "churned"
            c["total_paid"] = 0.0
            c["notes"] = "尝鲜体验；家庭组风控调整已全额退回 ¥249 下车"
            c["updated_at"] = now_iso()
            break
    db["renewals"].append({
        "id": f"ren_refund_{uuid.uuid4().hex[:6]}",
        "customer_id": refund_cust["id"],
        "type": "refund",
        "date": d_offset(-2),
        "amount": -249.0,
        "billing_cycle": "月付",
        "custom_days": None,
        "old_expire_date": refund_cust["expire_date"],
        "new_expire_date": d_offset(-2),
        "notes": "风控全额退款下车",
    })
    store._save_db(db, create_backup=False)
    final_db = store.load_db()
    return {
        "groups": len(final_db["family_groups"]),
        "customers": len(final_db["customers"]),
        "renewals": len(final_db["renewals"]),
    }


# ---------- CLI 呈现与解析 ----------

def _print_table(headers: list[str], rows: list[list[Any]]) -> None:
    str_rows = [[str(cell) for cell in row] for row in rows]
    widths = [len(h) for h in headers]
    for row in str_rows:
        for i, cell in enumerate(row):
            # 中文宽字符简单估算
            w = sum(2 if ord(ch) > 127 else 1 for ch in cell)
            widths[i] = max(widths[i], w)

    def pad(text: str, width: int) -> str:
        w = sum(2 if ord(ch) > 127 else 1 for ch in text)
        return text + " " * max(0, width - w)

    print(" | ".join(pad(h, widths[i]) for i, h in enumerate(headers)))
    print("-+-".join("-" * w for w in widths))
    for row in str_rows:
        print(" | ".join(pad(cell, widths[i]) for i, cell in enumerate(row)))


def build_parser() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--data-dir", default=argparse.SUPPRESS, help="自定义数据目录（默认 ./data）")
    parent.add_argument("--inbox-dir", default=argparse.SUPPRESS, help="自定义微信流收件箱目录（默认 ./inbox）")

    parser = argparse.ArgumentParser(
        prog="crm.py",
        description="谷歌家庭组客户管理系统 CLI",
        parents=[parent],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # init
    sub.add_parser("init", parents=[parent], help="初始化空数据库与 CSV 文件")

    # list
    p_list = sub.add_parser("list", parents=[parent], help="查看客户列表")
    p_list.add_argument(
        "--status",
        default="all",
        choices=["all", "active", "remind", "overdue", "due_today", "expiring_soon", "normal", "churned", "paused"],
        help="筛选状态",
    )
    p_list.add_argument("--group", help="按家庭组 ID 或名称筛选")
    p_list.add_argument("--search", help="关键词搜索（邮箱/微信名/来源昵称/备注）")
    p_list.add_argument("--format", dest="fmt", default="table", choices=["table", "json"], help="输出格式")

    # add
    p_add = sub.add_parser("add", parents=[parent], help="新增客户")
    p_add.add_argument("--email", required=True, help="客户谷歌邮箱")
    p_add.add_argument("--wechat", required=True, help="客户微信名")
    p_add.add_argument("--price", required=True, type=float, help="价格（元）")
    p_add.add_argument("--source", default="", help="来源（如 闲鱼/小红书/微信群/老客推荐）")
    p_add.add_argument("--source-nick", default="", help="来源昵称")
    p_add.add_argument("--group", default="", help="所属家庭组名称或 ID（不存在时自动创建）")
    p_add.add_argument("--cycle", default="月付", help="计费周期：月付/季付/年付/自定义")
    p_add.add_argument("--custom-days", type=int, help="自定义周期天数")
    p_add.add_argument("--first-date", help="初次加单日期 YYYY-MM-DD（默认今天）")
    p_add.add_argument("--expire-date", help="显式指定到期日期 YYYY-MM-DD")
    p_add.add_argument("--renewals", type=int, default=0, help="历史已续费次数（默认 0）")
    p_add.add_argument("--total-paid", type=float, help="累计实收金额（不填则自动推算）")
    p_add.add_argument("--status", default="active", choices=list(VALID_STATUSES), help="状态")
    p_add.add_argument("--notes", default="", help="备注")
    p_add.add_argument("--force", action="store_true", help="忽略重复邮箱校验")

    # batch-import
    p_batch = sub.add_parser("batch-import", parents=[parent], help="从 JSON 文件批量导入客户")
    p_batch.add_argument("json_file", help="包含客户对象数组的 JSON 文件路径")
    p_batch.add_argument("--on-duplicate", default="skip", choices=["skip", "update"], help="重复邮箱处理策略")

    # renew
    p_renew = sub.add_parser("renew", parents=[parent], help="一键续费")
    p_renew.add_argument("target", help="客户 ID 或谷歌邮箱")
    p_renew.add_argument("--price", type=float, help="本次续费金额（默认沿用原价）")
    p_renew.add_argument("--cycle", help="本次续费周期（默认沿用原周期）")
    p_renew.add_argument("--custom-days", type=int, help="自定义周期天数")
    p_renew.add_argument("--date", dest="renew_date", help="续费日期 YYYY-MM-DD（默认今天）")
    p_renew.add_argument("--new-expire", help="显式指定续费后新到期日 YYYY-MM-DD")
    p_renew.add_argument("--base", default="auto", choices=["auto", "expire", "today"], help="顺延基准日策略")
    p_renew.add_argument("--notes", default="", help="续费备注")

    # update
    p_upd = sub.add_parser("update", parents=[parent], help="修改客户资料")
    p_upd.add_argument("target", help="客户 ID 或谷歌邮箱")
    p_upd.add_argument("--email")
    p_upd.add_argument("--wechat")
    p_upd.add_argument("--source")
    p_upd.add_argument("--source-nick")
    p_upd.add_argument("--group")
    p_upd.add_argument("--price", type=float)
    p_upd.add_argument("--cycle")
    p_upd.add_argument("--custom-days", type=int)
    p_upd.add_argument("--first-date")
    p_upd.add_argument("--expire-date")
    p_upd.add_argument("--renewals", type=int)
    p_upd.add_argument("--total-paid", type=float)
    p_upd.add_argument("--status", choices=list(VALID_STATUSES))
    p_upd.add_argument("--notes")

    # churn
    p_churn = sub.add_parser("churn", parents=[parent], help="标记客户已下车")
    p_churn.add_argument("target", help="客户 ID 或谷歌邮箱")
    p_churn.add_argument("--notes", help="下车备注")

    # delete
    p_del = sub.add_parser("delete", parents=[parent], help="删除客户记录")
    p_del.add_argument("target", help="客户 ID 或谷歌邮箱")

    # remind
    p_rem = sub.add_parser("remind", parents=[parent], help="生成到期提醒名单与续费话术")
    p_rem.add_argument("--days", type=int, help="提前提醒天数（默认读取配置 3 天）")
    p_rem.add_argument("--format", dest="fmt", default="text", choices=["text", "json", "markdown"], help="输出格式")

    # groups
    p_grp = sub.add_parser("groups", parents=[parent], help="管理家庭组车次")
    grp_sub = p_grp.add_subparsers(dest="group_cmd", required=True)
    grp_sub.add_parser("list", parents=[parent], help="列出家庭组及剩余空位")

    p_gadd = grp_sub.add_parser("add", parents=[parent], help="新增家庭组")
    p_gadd.add_argument("--name", required=True, help="车次名称（如 ultra-us-01）")
    p_gadd.add_argument("--owner-email", default="", help="主号邮箱")
    p_gadd.add_argument("--capacity", type=int, default=5, help="总席位（默认 5）")
    p_gadd.add_argument("--region", default="", help="地区")
    p_gadd.add_argument("--plan-type", help="套餐类型：Ultra/Pro/其他")
    p_gadd.add_argument("--start-date", help="车次创建/计费起始日 YYYY-MM-DD")
    p_gadd.add_argument("--monthly-cost", type=float, default=0.0, help="当月成本（元）")
    p_gadd.add_argument("--notes", default="", help="备注")

    p_gupd = grp_sub.add_parser("update", parents=[parent], help="更新家庭组")
    p_gupd.add_argument("target", help="家庭组 ID 或名称")
    p_gupd.add_argument("--name")
    p_gupd.add_argument("--owner-email")
    p_gupd.add_argument("--capacity", type=int)
    p_gupd.add_argument("--region")
    p_gupd.add_argument("--plan-type")
    p_gupd.add_argument("--start-date")
    p_gupd.add_argument("--monthly-cost", type=float)
    p_gupd.add_argument("--notes")

    p_gdel = grp_sub.add_parser("delete", parents=[parent], help="删除家庭组")
    p_gdel.add_argument("target", help="家庭组 ID 或名称")

    # stats
    p_stats = sub.add_parser("stats", parents=[parent], help="查看营收与席位统计")
    p_stats.add_argument("--format", dest="fmt", default="text", choices=["text", "json"])

    # finance
    p_fin = sub.add_parser("finance", parents=[parent], help="查看各车次收支进度、回本节点与封号退款精算")
    p_fin.add_argument("--group", help="按家庭组 ID 或名称筛选")
    p_fin.add_argument("--format", dest="fmt", default="text", choices=["text", "json"])

    # inbox
    p_inbox = sub.add_parser("inbox", parents=[parent], help="查看或标记微信流收件箱")
    in_sub = p_inbox.add_subparsers(dest="inbox_cmd", required=True)
    in_sub.add_parser("list", parents=[parent], help="列出收件箱文件")
    p_indone = in_sub.add_parser("mark-done", parents=[parent], help="标记收件箱文件已处理")
    p_indone.add_argument("filename")

    # export-csv
    sub.add_parser("export-csv", parents=[parent], help="导出 CSV 文件")

    # seed-demo
    p_seed = sub.add_parser("seed-demo", parents=[parent], help="写入本地脱敏演示数据（用于体验看板与截图）")
    p_seed.add_argument("--force", action="store_true", help="覆盖当前数据目录中的已有数据")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    store = CrmStore(
        data_dir=getattr(args, "data_dir", None),
        inbox_dir=getattr(args, "inbox_dir", None),
    )
    store.ensure_initialized()

    try:
        if args.command == "init":
            c_csv, r_csv = store.export_csv()
            print(f"已初始化数据库：{store.db_path}")
            print(f"CSV 导出就绪：{c_csv} | {r_csv}")
            return 0

        if args.command == "list":
            state = store.get_enriched_state()
            items = state["customers"]
            if args.status == "active":
                items = [c for c in items if c["status"] == "active"]
            elif args.status == "remind":
                items = [c for c in items if c["needs_remind"]]
            elif args.status != "all":
                items = [c for c in items if c["alert_level"] == args.status]

            if args.group:
                g_key = args.group.strip().lower()
                items = [
                    c for c in items
                    if (c.get("family_group_id") or "").lower() == g_key
                    or (c.get("family_group_name") or "").lower() == g_key
                ]

            if args.search:
                kw = args.search.strip().lower()
                items = [
                    c for c in items
                    if any(
                        kw in str(c.get(f) or "").lower()
                        for f in ("email", "wechat_name", "source", "source_nickname", "notes", "family_group_name")
                    )
                ]

            if args.fmt == "json":
                print(json.dumps(items, ensure_ascii=False, indent=2))
            else:
                if not items:
                    print("暂无符合条件的客户记录。")
                    return 0
                headers = ["ID", "邮箱", "微信名", "来源/昵称", "车次", "价格/周期", "初次加单", "到期日", "状态", "续费"]
                rows = []
                for c in items:
                    src = f"{c['source']}/{c['source_nickname']}".strip("/") or "-"
                    rows.append([
                        c["id"],
                        c["email"],
                        c["wechat_name"],
                        src,
                        c["family_group_name"] or "-",
                        f"{format_price(c['price'])}元/{c['billing_cycle']}",
                        c["first_order_date"],
                        c["expire_date"],
                        c["alert_label"],
                        f"{c['renewal_count']}次",
                    ])
                _print_table(headers, rows)
            return 0

        if args.command == "add":
            cust = store.add_customer(
                email=args.email,
                wechat_name=args.wechat,
                price=args.price,
                source=args.source,
                source_nickname=args.source_nick,
                family_group=args.group,
                billing_cycle=args.cycle,
                custom_days=args.custom_days,
                first_order_date=args.first_date,
                expire_date=args.expire_date,
                renewal_count=args.renewals,
                total_paid=args.total_paid,
                status=args.status,
                notes=args.notes,
                force=args.force,
            )
            print(f"新增成功：{cust['wechat_name']} ({cust['email']}) | 到期日：{cust['expire_date']} | ID：{cust['id']}")
            return 0

        if args.command == "batch-import":
            p = Path(args.json_file)
            records = json.loads(p.read_text(encoding="utf-8"))
            res = store.batch_import(records, on_duplicate=args.on_duplicate)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.command == "renew":
            cust, ren = store.renew_customer(
                args.target,
                price=args.price,
                billing_cycle=args.cycle,
                custom_days=args.custom_days,
                renew_date=args.renew_date,
                new_expire_date=args.new_expire,
                base_mode=args.base,
                notes=args.notes,
            )
            print(
                f"续费成功：{cust['wechat_name']} ({cust['email']}) | "
                f"{ren['old_expire_date']} -> {ren['new_expire_date']} | "
                f"第 {cust['renewal_count']} 次续费 | 实收 {format_price(ren['amount'])} 元"
            )
            return 0

        if args.command == "update":
            cust = store.update_customer(
                args.target,
                email=args.email,
                wechat_name=args.wechat,
                source=args.source,
                source_nickname=args.source_nick,
                family_group=args.group,
                price=args.price,
                billing_cycle=args.cycle,
                custom_days=args.custom_days,
                first_order_date=args.first_date,
                expire_date=args.expire_date,
                renewal_count=args.renewals,
                total_paid=args.total_paid,
                status=args.status,
                notes=args.notes,
            )
            print(f"更新成功：{cust['wechat_name']} ({cust['email']}) | 到期日：{cust['expire_date']}")
            return 0

        if args.command == "churn":
            cust = store.churn_customer(args.target, notes=args.notes)
            print(f"已标记下车：{cust['wechat_name']} ({cust['email']})")
            return 0

        if args.command == "delete":
            cust = store.delete_customer(args.target)
            print(f"已删除客户：{cust['wechat_name']} ({cust['email']})")
            return 0

        if args.command == "remind":
            items = store.get_reminders(days=args.days)
            if args.fmt == "json":
                print(json.dumps(items, ensure_ascii=False, indent=2))
                return 0
            if not items:
                print("暂无需要提醒续费的客户。")
                return 0
            if args.fmt == "markdown":
                print(f"## 待续费客户提醒（共 {len(items)} 人）\n")
                for i, c in enumerate(items, 1):
                    print(f"### {i}. {c['wechat_name']}（{c['alert_label']}）")
                    print(f"- 邮箱：`{c['email']}` | 价格：{format_price(c['price'])}元/{c['billing_cycle']} | 到期：{c['expire_date']}")
                    print(f"- 微信话术：\n> {c['reminder_text']}\n")
                return 0
            print(f"共 {len(items)} 位客户需要提醒续费：")
            print("=" * 60)
            for i, c in enumerate(items, 1):
                print(f"[{i}] {c['wechat_name']} | {c['email']} | {c['alert_label']} | 到期 {c['expire_date']}")
                print(f"话术：{c['reminder_text']}")
                print("-" * 60)
            return 0

        if args.command == "groups":
            if args.group_cmd == "list":
                groups = store.get_enriched_state()["family_groups"]
                if not groups:
                    print("暂无家庭组车次。")
                    return 0
                headers = ["ID", "名称", "套餐", "起始日", "月成本", "主号邮箱", "地区", "已占/总席位", "空位", "备注"]
                rows = [
                    [
                        g["id"],
                        g["name"],
                        g.get("plan_type") or "-",
                        g.get("start_date") or "-",
                        f"{format_price(g.get('monthly_cost', 0))}元",
                        g.get("owner_email") or "-",
                        g.get("region") or "-",
                        f"{g['used_seats']}/{g['capacity']}",
                        g["free_seats"],
                        g.get("notes") or "-",
                    ]
                    for g in groups
                ]
                _print_table(headers, rows)
                return 0
            if args.group_cmd == "add":
                g = store.add_group(
                    args.name,
                    args.owner_email,
                    args.capacity,
                    args.region,
                    args.notes,
                    plan_type=args.plan_type,
                    start_date=args.start_date,
                    monthly_cost=args.monthly_cost,
                )
                print(f"家庭组创建成功：{g['name']}（{g['plan_type']}，起始 {g['start_date']}，月成本 {format_price(g['monthly_cost'])}元，容量 {g['capacity']}，ID：{g['id']}）")
                return 0
            if args.group_cmd == "update":
                g = store.update_group(
                    args.target,
                    name=args.name,
                    owner_email=args.owner_email,
                    capacity=args.capacity,
                    region=args.region,
                    notes=args.notes,
                    plan_type=args.plan_type,
                    start_date=args.start_date,
                    monthly_cost=args.monthly_cost,
                )
                print(f"家庭组已更新：{g['name']}（{g['plan_type']}，起始 {g['start_date']}，月成本 {format_price(g['monthly_cost'])}元，容量 {g['capacity']}）")
                return 0
            if args.group_cmd == "delete":
                g = store.delete_group(args.target)
                print(f"已删除家庭组：{g['name']}")
                return 0

        if args.command == "stats":
            st = store.get_enriched_state()["stats"]
            if args.fmt == "json":
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print(f"在车客户：{st['active_count']} 人（已下车 {st['churned_count']} / 暂停 {st['paused_count']}）")
                print(f"家庭组席位：{st['used_seats']} / {st['total_capacity']} 已占，剩余空位 {st['free_seats']} 个")
                print(f"待续费提醒：{st['remind_count']} 人（逾期 {st['overdue_count']} / 今日 {st['due_today_count']} / 即将到期 {st['expiring_soon_count']}）")
                print(
                    f"稳态月净利（折算）：{st['steady_monthly_net_profit']:+.2f} 元"
                    f"（折算月收 {format_price(st['mrr'])} 元 - 月成本 {format_price(st['monthly_cost'])} 元，日净 {st['daily_net_rate']:+.2f} 元/天）"
                )
                be_state = "已回本" if st["is_breakeven_reached"] else f"还差 {format_price(st['cost_gap_to_breakeven'])} 元"
                print(
                    f"当期车费回本进度：{format_price(st['cycle_earned_to_date'])} / {format_price(st['monthly_cost'])} 元"
                    f"（{st['cost_recovery_pct']}%，{be_state}）"
                )
                print(f"若今日全封应退：{format_price(st['refund_if_banned_today'])} 元（退完当期净盈亏：{st['net_profit_if_banned_today']:+.2f} 元）")
                print(f"未来30天预计续费：{format_price(st['next_30d_expected_revenue'])} 元")
                print(
                    f"累计净利（含风控与订阅成本）：{st['total_net_profit']:+.2f} 元"
                    f"（累计安全落袋 {format_price(st['total_safe_revenue'])} 元 - 累计订阅成本 {format_price(st['total_cost_paid'])} 元）"
                )
            return 0

        if args.command == "finance":
            state = store.get_enriched_state()
            groups = state["family_groups"]
            if args.group:
                gk = args.group.strip().lower()
                groups = [g for g in groups if g["id"].lower() == gk or g["name"].lower() == gk]
            if args.fmt == "json":
                print(json.dumps({"today": state["today"], "summary": state["finance_summary"], "groups": groups}, ensure_ascii=False, indent=2))
                return 0
            if not groups:
                print("暂无匹配的家庭组。")
                return 0
            for label, key in (("全部车次汇总", "all"), ("Ultra 汇总", "ultra_only"), ("Pro 汇总", "pro_only")):
                s_item = state["finance_summary"][key]
                print(
                    f"【{label} ({s_item['group_count']}车)】月成本 {format_price(s_item['monthly_cost'])}元 | "
                    f"折算月收(MRR) {format_price(s_item['mrr'])}元 | 稳态月净利 {s_item['steady_monthly_net_profit']:+.2f}元 (日净 {s_item['daily_net_rate']:+.2f}元/天) | "
                    f"当期回本进度 {format_price(s_item['cycle_earned_to_date'])}/{format_price(s_item['monthly_cost'])}元 ({s_item['cost_recovery_pct']}%) | "
                    f"在车实收 {format_price(s_item['active_collected'])}元 | 日均落袋 {format_price(s_item['daily_earned_rate'])}元/天 | "
                    f"若今日封号应退 {format_price(s_item['refund_if_banned_today'])}元 | 累计净利 {s_item['total_net_profit']:+.2f}元"
                )
            print("=" * 72)
            for g in groups:
                f = g["finance"]
                if f["breakeven_status"] == "zero_cost":
                    be_txt = "零成本（直接盈利）"
                elif f["breakeven_status"] == "reached":
                    be_txt = f"已回本（{f['breakeven_date']}）"
                elif f["breakeven_status"] == "projected":
                    be_txt = f"预计 {f['breakeven_date']} 回本（还剩 {f['breakeven_days_left']} 天，差 {format_price(f['cost_gap_to_breakeven'])}元）"
                else:
                    be_txt = f"当月预计最高落袋 {format_price(f['cycle_max_earned'])}元，仍差 {format_price(f['shortfall'])}元 回本"
                print(f"[{g['name']}] ({f['plan_type']} · {g.get('region') or '-'}) 周期 {f['cycle_start']} ~ {f['cycle_end']} ({f['cycle_elapsed_days']}/{f['cycle_total_days']}天)")
                print(
                    f"  月成本: {format_price(f['monthly_cost'])}元 (每日 {format_price(f['daily_cost_rate'])}元/天) | "
                    f"折算月收(MRR): {format_price(f['mrr'])}元 | 稳态月净利: {f['steady_monthly_net_profit']:+.2f}元 | "
                    f"在车实收: {format_price(f['active_collected'])}元 | 日均收入: {format_price(f['daily_earned_rate'])}元/天 | "
                    f"当期回本进度: {format_price(f['cycle_earned_to_date'])}/{format_price(f['monthly_cost'])}元 ({f['cost_recovery_pct']}%)"
                )
                print(
                    f"  回本节点: {be_txt} | 若今日被封应退: {format_price(f['refund_if_banned_today'])}元 | "
                    f"累计净利: {f['total_net_profit']:+.2f}元 (安全落袋 {format_price(f['total_safe_revenue'])}元 - 订阅成本 {format_price(f['total_cost_paid'])}元)"
                )
                if f["members_breakdown"]:
                    headers = ["客户", "邮箱", "实付", "日均", "已用/总天", "已落袋", "封号应退"]
                    rows = [
                        [
                            m["wechat_name"],
                            m["email"],
                            f"{format_price(m['period_amount'])}元",
                            f"{format_price(m['daily_rate'])}元/天",
                            f"{m['elapsed_days']}/{m['total_days']}天",
                            f"{format_price(m['earned_total'])}元",
                            f"{format_price(m['refund_if_banned'])}元",
                        ]
                        for m in f["members_breakdown"]
                    ]
                    _print_table(headers, rows)
                print("-" * 72)
            return 0

        if args.command == "inbox":
            if args.inbox_cmd == "list":
                files = store.list_inbox()
                if not files:
                    print(f"收件箱为空（目录：{store.inbox_dir}）。")
                    return 0
                headers = ["文件名", "大小(B)", "修改时间", "状态"]
                rows = [[f["filename"], f["size"], f["mtime"], "已处理" if f["done"] else "待处理"] for f in files]
                _print_table(headers, rows)
                return 0
            if args.inbox_cmd == "mark-done":
                store.mark_inbox_done(args.filename, True)
                print(f"已标记为处理完成：{args.filename}")
                return 0

        if args.command == "export-csv":
            c_csv, r_csv = store.export_csv()
            print(f"导出完成：{c_csv} | {r_csv}")
            return 0

        if args.command == "seed-demo":
            res = seed_demo_data(store, force=args.force)
            print(f"演示数据已写入（{store.data_dir}）：{res['groups']} 个车次 / {res['customers']} 位客户 / {res['renewals']} 条流水")
            return 0

    except Exception as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
