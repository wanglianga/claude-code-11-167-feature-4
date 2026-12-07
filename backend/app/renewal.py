"""续约 / 不续约通知办理引擎。

核心认知（直接来自业务事实）：
    “合同写了到期自动续约，系统建一条‘不续约待办’并不能阻止续约”。只有在约定通知窗内取得
    **合格的通知送达证据**，不续约才生效。因此本模块把「业务决定」「批准」「发件」「送达」
    「撤销」「补办」「结果认定」拆成互相独立、各自留痕的事实，平台只执行已批准动作，
    不替企业作任何商业选择。

关键约定（虚构）：
    - 通知窗以「对方公司工作日历」编号：第 10 至第 20 个对方工作日，末日包含。
    - 通知须在窗口内由对方模拟收件端**确认收到**（delivered）才有效；发出、接口接受、
      真正送达三者分开记录，接口接收不等于送达。
    - 一旦有效送达，不续约不可单方撤回，需对方另行同意恢复。
    - 工作日历为固定虚构表；未覆盖的月份拒绝操作，绝不猜测节假日。

执行策略（开发者确定，二选一，本平台默认 early）：
    - early：窗口第 10 日（窗口开始）即发，较早拿到送达证据，失败补办余量更大；
      但企业事后改主意需要对方配合恢复。
    - late ：留到距末日还余 2 个对方工作日的执行点（即第 18 日）才发，延长内部撤销未发
      动作的窗口；但末期拒收 / 未知状态的恢复余量更小。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any, Callable

from .db import (
    ROLE_APPROVER,
    ROLE_COUNTER,
    ROLE_LEGAL,
    ROLE_OFFICER,
    add_fact,
    connect,
    new_id,
    now_iso,
    row_to_dict,
)
from .errors import ApiError

# --------------------------------------------------------------------------- #
# 固定虚构工作日历（覆盖外拒绝猜节假日）
# --------------------------------------------------------------------------- #
# 每个日历按「被覆盖月份」给出明确的非工作日（虚构年假 / 盘点等）；其余周一至周五视为工作日。
# 绝不对未列出的月份推断节假日；请求落在未覆盖月份时返回 E_CALENDAR_NOT_COVERED。
CALENDARS: dict[str, dict[str, Any]] = {
    "hongji": {
        "name": "宏基建设集团工作日历（虚构）",
        "short": "宏基历",
        "covered_months": ["2026-11", "2026-12", "2027-01"],
        "fictional_off_days": {
            "2026-11": ["2026-11-11"],
            "2026-12": ["2026-12-08", "2026-12-25"],
            "2027-01": ["2027-01-01"],
        },
    },
    "mingjiang": {
        "name": "明江建工集团工作日历（虚构，对方年假不同）",
        "short": "明江历",
        "covered_months": ["2026-11", "2026-12", "2027-01"],
        "fictional_off_days": {
            "2026-11": ["2026-11-11", "2026-11-12"],
            "2026-12": ["2026-12-14", "2026-12-15", "2026-12-31"],
            "2027-01": ["2027-01-01", "2027-01-04"],
        },
    },
}

STRATEGY_EARLY = "early"
STRATEGY_LATE = "late"
STRATEGY_LABEL = {
    "early": "早发（窗口开始即发，默认策略）",
    "late": "晚发（距末日还余 2 个对方工作日才发）",
}

INTENT_RENEW = "renew"
INTENT_NON_RENEW = "non_renew"

OUTCOME_EFFECTIVE_NON_RENEW = "effective_non_renew"
OUTCOME_AUTO_RENEWED = "auto_renewed"
OUTCOME_PENDING = "pending_review"

DEFAULT_DELIVERY_RULE = (
    "通知在允许窗（第 10 至第 20 个对方工作日，末日包含）内由对方模拟收件端确认收到方为有效送达；"
    "发出时刻、接口接受与真正送达分别为独立事实，接口已接受不视为送达。"
)


def today() -> date:
    return date.today()


def _d(s: str | date | None) -> date | None:
    if s is None:
        return None
    if isinstance(s, date) and not isinstance(s, datetime):
        return s
    return date.fromisoformat(str(s)[:10])


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def calendar_info(cal_id: str) -> dict[str, Any]:
    cal = CALENDARS.get(cal_id)
    if cal is None:
        raise ApiError(404, "CALENDAR_NOT_FOUND", f"未知工作日历：{cal_id}")
    return cal


def month_workdays(cal_id: str, year: int, month: int) -> list[date]:
    """返回该日历某月的对方工作日（周一至周五，扣除固定虚构非工作日）。未覆盖则拒绝。"""
    cal = calendar_info(cal_id)
    mk = f"{year:04d}-{month:02d}"
    if mk not in cal["covered_months"]:
        raise ApiError(
            422, "E_CALENDAR_NOT_COVERED",
            f"工作日历「{cal['short']}」未覆盖 {mk}，系统拒绝猜测节假日。"
            f"请改用已覆盖月份或由管理员补充固定虚构工作日表。",
            details={"calendar": cal_id, "month": mk, "covered_months": cal["covered_months"]},
        )
    off = set(cal["fictional_off_days"].get(mk, []))
    days: list[date] = []
    cur = date(year, month, 1)
    while cur.month == month:
        if cur.weekday() < 5 and cur.isoformat() not in off:  # 0=Mon
            days.append(cur)
        cur += timedelta(days=1)
    return days


def nth_workday(cal_id: str, year: int, month: int, n: int) -> date:
    wds = month_workdays(cal_id, year, month)
    if n < 1 or n > len(wds):
        raise ApiError(
            422, "E_WORKDAY_INDEX_OUT_OF_RANGE",
            f"该月「{cal_id}」对方工作日只有 {len(wds)} 天，无法取第 {n} 个工作日。",
            details={"calendar": cal_id, "month": f"{year:04d}-{month:02d}", "count": len(wds)},
        )
    return wds[n - 1]


def workday_index_of(cal_id: str, d: date) -> int | None:
    try:
        wds = month_workdays(cal_id, d.year, d.month)
    except ApiError:
        return None
    for i, wd in enumerate(wds, start=1):
        if wd == d:
            return i
    return None


def next_workday(cal_id: str, d: date) -> date:
    cur = d + timedelta(days=1)
    for _ in range(400):
        try:
            wds = month_workdays(cal_id, cur.year, cur.month)
        except ApiError as exc:
            raise ApiError(422, "E_CALENDAR_NOT_COVERED",
                           f"计算送达日时越过未覆盖月份：{exc.message}", details=exc.details)
        for wd in wds:
            if wd >= cur:
                return wd
        cur = date(cur.year + (1 if cur.month == 12 else 0), 1 if cur.month == 12 else cur.month + 1, 1)
    raise ApiError(500, "E_CAL_LOOP", "工作日历推进异常")


# --------------------------------------------------------------------------- #
# 基础读取
# --------------------------------------------------------------------------- #
def _contract(conn, cid: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM contracts WHERE id=?", (cid,)).fetchone()
    if row is None:
        raise ApiError(404, "CONTRACT_NOT_FOUND", f"合同不存在：{cid}")
    return dict(row)


def _terms(conn, cid: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM renewal_terms WHERE contract_id=?", (cid,)).fetchone()
    if row is None:
        raise ApiError(404, "NO_RENEWAL_TERMS",
                       "该合同尚未录入续约条款（到期日 / 通知允许窗 / 送达判据）。请先由合约管理员录入。")
    return dict(row)


def _actor_account(account_id: str | None) -> dict[str, Any]:
    from .services import get_account
    return get_account(account_id)


def _require(actor: dict[str, Any], *roles: str) -> None:
    if actor.get("role") not in roles:
        raise ApiError(403, "FORBIDDEN_ROLE",
                       f"账号 {actor.get('display_name')}（{actor.get('role')}）无权执行该操作，需要角色：{', '.join(roles)}")


def _describe_day(cal_id: str, d: date) -> str:
    idx = workday_index_of(cal_id, d)
    label = "对方工作日" if idx else "非对方工作日"
    wk = "一二三四五六日"[d.weekday()]
    return f"{d.isoformat()}（周{wk}，{label}{f'第{idx}个' if idx else ''}）"


# --------------------------------------------------------------------------- #
# 合同期限录入 / 预览
# --------------------------------------------------------------------------- #
def upsert_terms(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    """合约管理员录入双方确认的到期日、通知窗（工作日编号）、对方日历与送达判据。"""
    _require(actor, ROLE_OFFICER)
    cal_id = body.get("calendar") or "hongji"
    calendar_info(cal_id)
    expiry = _d(body.get("expiry_date"))
    if expiry is None:
        raise ApiError(422, "VALIDATION", "到期日 expiry_date 必填（YYYY-MM-DD）")
    ws_day = int(body.get("window_start_day", 10))
    we_day = int(body.get("window_end_day", 20))
    if ws_day < 1 or we_day < ws_day or we_day > 31:
        raise ApiError(422, "VALIDATION", "通知窗工作日编号非法：需 1 ≤ start ≤ end ≤ 31")
    strategy = body.get("send_strategy", STRATEGY_EARLY)
    if strategy not in (STRATEGY_EARLY, STRATEGY_LATE):
        raise ApiError(422, "VALIDATION", "send_strategy 必须是 early 或 late")
    delivery_rule = (body.get("delivery_rule") or DEFAULT_DELIVERY_RULE).strip()
    # 到期日必须晚于窗口末日（否则窗口无意义）
    wdays = month_workdays(cal_id, expiry.year, expiry.month)
    if we_day > len(wdays):
        raise ApiError(422, "E_WORKDAY_INDEX_OUT_OF_RANGE",
                       f"到期月对方工作日只有 {len(wdays)} 天，无法设定窗口末日为第 {we_day} 个工作日")
    window_end = wdays[we_day - 1]
    window_start = wdays[ws_day - 1]
    if expiry < window_end:
        raise ApiError(422, "E_EXPIRY_BEFORE_WINDOW",
                       f"到期日 {expiry} 早于通知窗末日 {window_end}，窗口核算不自洽",
                       details={"expiry": _iso(expiry), "window_end": _iso(window_end)})
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        existing = conn.execute("SELECT * FROM renewal_terms WHERE contract_id=?", (cid,)).fetchone()
        version = int(existing["version"]) + 1 if existing else 1
        ts = now_iso()
        conn.execute(
            "INSERT INTO renewal_terms(contract_id,calendar,expiry_date,window_start_day,window_end_day,"
            "delivery_rule,send_strategy,receiver_script_json,version,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(contract_id) DO UPDATE SET "
            "calendar=excluded.calendar, expiry_date=excluded.expiry_date, window_start_day=excluded.window_start_day, "
            "window_end_day=excluded.window_end_day, delivery_rule=excluded.delivery_rule, send_strategy=excluded.send_strategy, "
            "version=excluded.version, updated_at=excluded.updated_at",
            (cid, cal_id, _iso(expiry), ws_day, we_day, delivery_rule, strategy,
             existing["receiver_script_json"] if existing else "[]", version, ts, ts))
        if body.get("receiver_script") is not None:
            conn.execute("UPDATE renewal_terms SET receiver_script_json=? WHERE contract_id=?",
                         (json.dumps(body["receiver_script"], ensure_ascii=False), cid))
        add_fact(conn, cid, "renewal_terms_set", account_id=actor["id"], side="A",
                 detail={"calendar": cal_id, "expiry": _iso(expiry), "window": [ws_day, we_day],
                         "strategy": strategy, "version": version, "delivery_rule": delivery_rule},
                 created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return renewal_overview(actor, cid)


def _plan(terms: dict[str, Any]) -> dict[str, Any]:
    cal_id = terms["calendar"]
    expiry = _d(terms["expiry_date"])
    ws = int(terms["window_start_day"])
    we = int(terms["window_end_day"])
    wdays = month_workdays(cal_id, expiry.year, expiry.month)
    window_start = wdays[ws - 1]
    window_end = wdays[we - 1]
    # 早发 = 窗口开始；晚发 = 距末日还余 2 个工作日的执行点
    if terms["send_strategy"] == STRATEGY_LATE:
        exec_idx = max(ws, we - 2)
        exec_date = wdays[exec_idx - 1]
        exec_desc = f"第{exec_idx}个对方工作日（距末日还余 {we - exec_idx} 个对方工作日）"
    else:
        exec_idx = ws
        exec_date = wdays[ws - 1]
        exec_desc = f"第{exec_idx}个对方工作日（窗口开始）"
    preview = []
    for i, d in enumerate(wdays, start=1):
        if i < ws or i > we:
            continue
        preview.append({
            "day": i, "date": d.isoformat(), "weekday": "一二三四五六日"[d.weekday()],
            "in_window": True, "is_planned_send": i == exec_idx,
            "is_window_start": i == ws, "is_window_end": i == we,
        })
    return {
        "calendar": cal_id, "calendar_name": CALENDARS[cal_id]["name"],
        "expiry": expiry.isoformat(),
        "window_start_day": ws, "window_end_day": we,
        "window_start": window_start.isoformat(), "window_end": window_end.isoformat(),
        "window_days": preview,
        "strategy": terms["send_strategy"], "strategy_label": STRATEGY_LABEL[terms["send_strategy"]],
        "planned_send_day": exec_idx, "planned_send_date": exec_date.isoformat(),
        "planned_send_desc": exec_desc,
        "delivery_deadline": window_end.isoformat(),
        "delivery_rule": terms["delivery_rule"],
        "terms_version": int(terms["version"]),
    }


def window_preview(cal_id: str, expiry: str | date, ws_day: int = 10, we_day: int = 20,
                   strategy: str = STRATEGY_EARLY, delivery_rule: str | None = None,
                   terms_version: int = 0) -> dict[str, Any]:
    """无状态窗口核算（供前端在保存前预览，也可对比不同对方日历）。"""
    if strategy not in (STRATEGY_EARLY, STRATEGY_LATE):
        raise ApiError(422, "VALIDATION", "send_strategy 必须是 early 或 late")
    exp = _d(expiry)
    if exp is None:
        raise ApiError(422, "VALIDATION", "expiry 必填")
    tmp = {"calendar": cal_id, "expiry_date": exp.isoformat(), "window_start_day": ws_day,
           "window_end_day": we_day, "send_strategy": strategy,
           "delivery_rule": delivery_rule or DEFAULT_DELIVERY_RULE, "version": terms_version}
    plan = _plan(tmp)
    if _d(plan["expiry"]) < _d(plan["window_end"]):
        raise ApiError(422, "E_EXPIRY_BEFORE_WINDOW",
                       f"到期日 {plan['expiry']} 早于通知窗末日 {plan['window_end']}，窗口核算不自洽",
                       details={"expiry": plan["expiry"], "window_end": plan["window_end"]})
    return plan


# --------------------------------------------------------------------------- #
# 业务决定 + 管理员核依据批准
# --------------------------------------------------------------------------- #
def _decision(conn, cid: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM renewal_decisions WHERE contract_id=? ORDER BY rowid DESC LIMIT 1",
                       (cid,)).fetchone()
    return dict(row) if row else None


def _notice(conn, cid: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM renewal_notices WHERE contract_id=? ORDER BY rowid DESC LIMIT 1",
                       (cid,)).fetchone()
    return dict(row) if row else None


def _notice_by_id(conn, nid: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM renewal_notices WHERE id=?", (nid,)).fetchone()
    if row is None:
        raise ApiError(404, "NOTICE_NOT_FOUND", nid)
    return dict(row)


def business_decide(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    """业务负责人作出续约/不续约决定（不随后台自动执行，需管理员核依据批准）。"""
    _require(actor, ROLE_APPROVER)
    intent = body.get("intent")
    if intent not in (INTENT_RENEW, INTENT_NON_RENEW):
        raise ApiError(422, "VALIDATION", "intent 必须是 renew 或 non_renew")
    decided_on = _d(body.get("decided_on")) or today()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        terms = _terms(conn, cid)
        plan = _plan(terms)
        cur = _decision(conn, cid)
        if cur and cur["status"] in ("proposed", "approved"):
            raise ApiError(409, "DECISION_OPEN",
                           "已存在未结决的业务决定；请先由其撤销或完成执行后再作新决定。",
                           details={"decision_id": cur["id"], "status": cur["status"]})
        did = new_id("rd")
        ts = now_iso()
        conn.execute(
            "INSERT INTO renewal_decisions(id,contract_id,intent,decided_by,decided_on,note,status,"
            "criteria_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (did, cid, intent, actor["id"], _iso(decided_on), body.get("note", ""), "proposed",
             json.dumps(plan, ensure_ascii=False), ts, ts))
        add_fact(conn, cid, "renewal_business_decision", account_id=actor["id"], side="A",
                 detail={"decision_id": did, "intent": intent, "decided_on": _iso(decided_on),
                         "note": body.get("note", ""), "window_end": plan["window_end"]}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return renewal_overview(actor, cid)


def approve_decision(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    """合约管理员核依据（到期日/窗口核算/日历/送达判据）后批准；不续约决定批准即创建待发通知。"""
    _require(actor, ROLE_OFFICER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        terms = _terms(conn, cid)
        cur = _decision(conn, cid)
        if cur is None:
            raise ApiError(409, "NO_DECISION", "尚无业务负责人的续约/不续约决定，不能批准")
        if cur["status"] != "proposed":
            raise ApiError(409, "DECISION_NOT_PROPOSED", f"业务决定当前状态为 {cur['status']}，不可重复批准")
        plan = _plan(terms)
        # 核依据：过期窗口 / 到期日 / 日历覆盖都必须自洽，否则拒绝批准
        if _d(plan["expiry"]) < _d(plan["window_end"]):
            raise ApiError(422, "E_EXPIRY_BEFORE_WINDOW", "到期日早于窗口末日，依据不自洽")
        basis = body.get("basis") or "核验到期日、对方工作日窗与送达判据一致（虚构约定）"
        ts = now_iso()
        notice_id = None
        if cur["intent"] == INTENT_NON_RENEW:
            notice_id = new_id("rn")
            n_no = int(conn.execute("SELECT COALESCE(MAX(notice_no),0)+1 n FROM renewal_notices WHERE contract_id=?",
                                    (cid,)).fetchone()["n"])
            criteria = dict(plan)
            criteria["approved_at"] = ts
            conn.execute(
                "INSERT INTO renewal_notices(id,contract_id,decision_id,notice_no,status,send_strategy,"
                "planned_send_day,planned_send_date,calendar,expiry_date,window_start_day,window_end_day,"
                "delivery_rule,terms_version,criteria_json,risk_criteria_changed,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (notice_id, cid, cur["id"], n_no, "approved_pending_send", terms["send_strategy"],
                 plan["planned_send_day"], plan["planned_send_date"], terms["calendar"], terms["expiry_date"],
                 terms["window_start_day"], terms["window_end_day"], terms["delivery_rule"],
                 int(terms["version"]), json.dumps(criteria, ensure_ascii=False), 0, ts, ts))
        conn.execute(
            "UPDATE renewal_decisions SET status='approved', approved_by=?, approved_at=?, basis=?, "
            "updated_at=? WHERE id=?",
            (actor["id"], ts, basis, ts, cur["id"]))
        add_fact(conn, cid, "renewal_admin_approved", account_id=actor["id"], side="A",
                 detail={"decision_id": cur["id"], "intent": cur["intent"], "basis": basis,
                         "notice_id": notice_id, "planned_send_date": plan["planned_send_date"],
                         "strategy": plan["strategy"]}, created_at=ts)
        if notice_id:
            add_fact(conn, cid, "renewal_notice_approved_pending_send", account_id=actor["id"], side="A",
                     detail={"notice_id": notice_id, "planned_send_day": plan["planned_send_day"],
                             "planned_send_date": plan["planned_send_date"],
                             "note": "平台只执行已批准动作；发出前业务负责人仍可撤销批准"},
                     created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return renewal_overview(actor, cid)


# --------------------------------------------------------------------------- #
# 核准后撤销（发件前）
# --------------------------------------------------------------------------- #
def cancel_before_send(actor: dict[str, Any], cid: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """发件前撤销已批准的不续约（业务负责人撤回决定 / 管理员停办），不产生任何外部动作。"""
    _require(actor, ROLE_APPROVER, ROLE_OFFICER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        dec = _decision(conn, cid)
        notice = _notice(conn, cid)
        ts = now_iso()
        if dec is None:
            raise ApiError(409, "NO_DECISION", "无可撤销的业务决定")
        if dec["intent"] == INTENT_RENEW:
            conn.execute("UPDATE renewal_decisions SET status='cancelled', updated_at=? WHERE id=?",
                         (ts, dec["id"]))
            add_fact(conn, cid, "renewal_decision_cancelled", account_id=actor["id"], side="A",
                     detail={"decision_id": dec["id"], "intent": dec["intent"]}, created_at=ts)
            conn.commit()
            return renewal_overview(actor, cid)
        if notice is None:
            raise ApiError(409, "NO_NOTICE", "不续约决定尚未获批，无待发通知")
        # 关键：只有「已批准、尚未发出」才可撤销；已发出/已送达一律拒绝
        if notice["status"] == "approved_pending_send":
            conn.execute("UPDATE renewal_notices SET status='cancelled_before_send', updated_at=? WHERE id=?",
                         (ts, notice["id"]))
            conn.execute("UPDATE renewal_decisions SET status='cancelled', updated_at=? WHERE id=?",
                         (ts, dec["id"]))
            add_fact(conn, cid, "renewal_cancelled_before_send", account_id=actor["id"], side="A",
                     detail={"notice_id": notice["id"], "decision_id": dec["id"],
                             "note": "发件前撤销批准：未向模拟收件端发出任何动作"}, created_at=ts)
            conn.commit()
            return renewal_overview(actor, cid)
        if notice["status"] in ("sent_waiting", "pending_result", "delivered", "refused", "unknown", "restored"):
            raise ApiError(409, "ALREADY_SENT",
                           "通知已发出，不能再单方撤销批准；有效送达后须请求对方同意恢复合作。",
                           details={"notice_status": notice["status"]})
        raise ApiError(409, "NOTHING_TO_CANCEL", f"通知状态 {notice['status']} 不可撤销")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 执行策略：到点发件（模拟调度）
# --------------------------------------------------------------------------- #
def _receiver_next_result(conn, terms: dict[str, Any], notice: dict[str, Any]) -> dict[str, Any]:
    """按合同脚本决定本次发送的模拟收件端结果；脚本空则默认正常送达（下一对方工作日）。

    脚本按「该通知的第 N 次发送」顺序取用，第 1 项作用于第 1 次发送；脚本用尽后默认 delivered。
    """
    try:
        script = json.loads(terms.get("receiver_script_json") or "[]")
    except json.JSONDecodeError:
        script = []
    used = int(conn.execute("SELECT COUNT(*) n FROM renewal_attempts WHERE notice_id=?",
                            (notice["id"],)).fetchone()["n"])
    if used < len(script):
        item = script[used]
        if isinstance(item, str):
            return {"result": item}
        return dict(item)
    return {"result": "delivered"}


def _resolve_attempt(conn, attempt: dict[str, Any], cal_id: str, on_date: date) -> dict[str, Any]:
    """按窗口 + 判据判定一次发送尝试的送达结果是否成立，并落事实。"""
    send_day = _d(attempt["sent_on"])
    result = attempt["receiver_result"]
    result_on = _d(attempt["result_on"])
    send_idx = workday_index_of(cal_id, send_day) if send_day else None
    result_idx = workday_index_of(cal_id, result_on) if result_on else None
    # 窗口覆盖（用通知自带的原始窗口判据，历史证明保原内容）
    ws, we = int(attempt["window_start_day"]), int(attempt["window_end_day"])
    valid = bool(
        result == "delivered"
        and send_idx is not None and ws <= send_idx <= we
        and result_idx is not None and ws <= result_idx <= we
    )
    status = "delivered" if result == "delivered" else ("refused" if result == "refused" else "unknown")
    conn.execute("UPDATE renewal_attempts SET status=?, valid_delivery=?, updated_at=? WHERE id=?",
                 (status, 1 if valid else 0, now_iso(), attempt["id"]))
    return {"attempt_id": attempt["id"], "status": status, "valid": valid,
            "send_day": send_idx, "result_day": result_idx, "window": [ws, we],
            "sent_on": attempt["sent_on"], "result_on": attempt["result_on"]}


def run_executor(actor: dict[str, Any], cid: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """按契约选择的执行策略推进「已批准、待发」的不续约通知（幂等，可在任意业务日调用）。

    - 早发：到第 10 个对方工作日（窗口开始）即发；
    - 晚发：到距末日还余 2 个对方工作日的执行点才发；
    - 超出窗口末日仍未发出 -> 标记窗口错过（可能自动续约，待管理员认定）。
    """
    _require(actor, ROLE_OFFICER, ROLE_APPROVER)
    body = body or {}
    on_date = _d(body.get("on_date")) or today()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        terms = _terms(conn, cid)
        notice = _notice(conn, cid)
        if notice is None:
            raise ApiError(409, "NO_NOTICE", "无不续约通知可执行")
        result: dict[str, Any] = {"on_date": _iso(on_date), "notice_id": notice["id"], "action": "none"}
        if notice["status"] != "approved_pending_send":
            result["action"] = "skipped"
            result["notice_status"] = notice["status"]
            conn.commit()
            return {"executor": result, "overview": renewal_overview(actor, cid)}
        plan = _plan(terms)
        window_end = _d(plan["window_end"])
        planned = _d(notice["planned_send_date"])
        if on_date > window_end:
            conn.execute("UPDATE renewal_notices SET status='expired_no_proof', updated_at=? WHERE id=?",
                         (now_iso(), notice["id"]))
            add_fact(conn, cid, "renewal_window_missed", account_id=actor["id"], side="A",
                     detail={"notice_id": notice["id"], "on_date": _iso(on_date),
                             "window_end": plan["window_end"],
                             "note": "未在窗口内取得合格送达证据；可能自动续约，须由管理员认定，不得当作已送达"},
                     created_at=now_iso())
            result["action"] = "window_missed"
            conn.commit()
            return {"executor": result, "overview": renewal_overview(actor, cid)}
        if planned is None or on_date < _d(plan["window_start"]):
            # 窗口尚未开始：拒绝窗口外提前发送（即使已批准待发，也不得早于窗口开始）
            raise ApiError(409, "E_OUTSIDE_WINDOW",
                           f"当前业务日 {on_date} 早于通知窗开始 {plan['window_start']}，系统拒绝窗口外提前发送。",
                           details={"window_start": plan["window_start"], "on_date": _iso(on_date),
                                    "planned_send_date": notice["planned_send_date"]})
        if on_date < planned:
            result["action"] = "waiting"
            result["planned_send_date"] = notice["planned_send_date"]
            conn.commit()
            return {"executor": result, "overview": renewal_overview(actor, cid)}
        # 正式发出：同一通知号下创建一次发送尝试
        attempt = _create_attempt(conn, terms, notice, on_date)
        conn.execute("UPDATE renewal_notices SET status='sent_waiting', updated_at=? WHERE id=?",
                     (now_iso(), notice["id"]))
        add_fact(conn, cid, "renewal_notice_sent", account_id=actor["id"], side="A",
                 detail={"notice_id": notice["id"], "notice_no": notice["notice_no"],
                         "attempt_id": attempt["id"], "sent_on": _iso(on_date),
                         "scheduled_result_on": attempt["result_on"],
                         "note": "已发出 ≠ 已送达；须对方模拟收件端确认收到"},
                 created_at=now_iso())
        result["action"] = "sent"
        result["attempt_id"] = attempt["id"]
        result["scheduled_result_on"] = attempt["result_on"]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"executor": result, "overview": renewal_overview(actor, cid)}


def _create_attempt(conn, terms: dict[str, Any], notice: dict[str, Any], send_on: date) -> dict[str, Any]:
    """创建一次发送尝试。

    每次尝试都冻结「发出时」的窗口与送达判据（criteria_json 按当前合同条款快照），
    使更正只影响尚未结定动作，已发证明保原内容。
    """
    cal = terms["calendar"]
    n = int(conn.execute("SELECT COUNT(*) n FROM renewal_attempts WHERE notice_id=?",
                         (notice["id"],)).fetchone()["n"]) + 1
    spec = _receiver_next_result(conn, terms, notice)
    result_kind = spec.get("result", "delivered")
    plan_now = _plan(terms)
    window_end = _d(plan_now["window_end"])
    if result_kind == "delivered":
        latency = spec.get("latency_workdays")
        if latency is not None:
            latency = int(latency)
        elif send_on >= window_end:
            latency = 0  # 末日（含）发出：当日确认，仍落在窗口内
        else:
            latency = 1  # 正常：下一对方工作日送达
        result_on = send_on
        for _ in range(max(0, latency)):
            result_on = next_workday(cal, result_on)
    else:
        result_on = send_on  # 拒收 / 未知当日返回
    aid = new_id("rat")
    ts = now_iso()
    try:
        criteria = json.loads(notice["criteria_json"]) if notice.get("criteria_json") else {}
    except json.JSONDecodeError:
        criteria = {}
    criteria["attempt_calendar"] = cal
    criteria["attempt_window"] = [int(notice["window_start_day"]), int(notice["window_end_day"])]
    criteria["attempt_delivery_rule"] = notice["delivery_rule"]
    conn.execute(
        "INSERT INTO renewal_attempts(id,notice_id,contract_id,attempt_no,sent_on,sent_at,result_on,"
        "receiver_result,status,valid_delivery,window_start_day,window_end_day,calendar,delivery_rule,"
        "terms_version,receiver_note,criteria_json,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (aid, notice["id"], notice["contract_id"], n, _iso(send_on), ts, _iso(result_on),
         result_kind, "pending", 0, int(notice["window_start_day"]), int(notice["window_end_day"]),
         cal, notice["delivery_rule"], int(notice["terms_version"]), spec.get("note", ""),
         json.dumps(criteria, ensure_ascii=False), ts, ts))
    row = conn.execute("SELECT * FROM renewal_attempts WHERE id=?", (aid,)).fetchone()
    return dict(row)


# --------------------------------------------------------------------------- #
# 模拟收件端：送达 / 拒收 / 未知 / 按原通知号查状态 / 末日补办
# --------------------------------------------------------------------------- #
def receiver_tick(actor: dict[str, Any], cid: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """推进模拟收件端回执：把已到期的待定尝试落为送达/拒收/未知（对方模拟端时钟）。"""
    _require(actor, ROLE_COUNTER, ROLE_OFFICER, ROLE_APPROVER)
    body = body or {}
    on_date = _d(body.get("on_date")) or today()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        terms = _terms(conn, cid)
        notice = _notice(conn, cid)
        resolved: list[dict[str, Any]] = []
        if notice is not None:
            pend = conn.execute(
                "SELECT * FROM renewal_attempts WHERE notice_id=? AND status='pending' ORDER BY attempt_no",
                (notice["id"],)).fetchall()
            for a in pend:
                a = dict(a)
                if _d(a["result_on"]) and on_date >= _d(a["result_on"]):
                    r = _resolve_attempt(conn, a, terms["calendar"], on_date)
                    resolved.append(r)
            # 汇总通知状态
            all_att = [dict(r) for r in conn.execute(
                "SELECT * FROM renewal_attempts WHERE notice_id=? ORDER BY attempt_no", (notice["id"],)).fetchall()]
            delivered = [x for x in all_att if x["status"] == "delivered" and x["valid_delivery"]]
            latest = all_att[-1] if all_att else None
            if delivered:
                conn.execute("UPDATE renewal_notices SET status='delivered', updated_at=? WHERE id=?",
                             (now_iso(), notice["id"]))
            elif latest is not None and latest["status"] == "refused":
                conn.execute("UPDATE renewal_notices SET status='refused', updated_at=? WHERE id=?",
                             (now_iso(), notice["id"]))
            elif latest is not None and latest["status"] == "unknown":
                conn.execute("UPDATE renewal_notices SET status='unknown', updated_at=? WHERE id=?",
                             (now_iso(), notice["id"]))
            if resolved:
                add_fact(conn, cid, "renewal_receipt_tick", account_id=actor["id"],
                         side="B" if actor["role"] == ROLE_COUNTER else "A",
                         detail={"on_date": _iso(on_date), "resolved": resolved}, created_at=now_iso())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"on_date": _iso(on_date), "resolved": resolved, "overview": renewal_overview(actor, cid)}


def query_notice_status(actor: dict[str, Any], cid: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """按原通知号查状态（“未知不能换号轰炸，先查原结果”）。"""
    body = body or {}
    conn = connect()
    try:
        _contract(conn, cid)
        terms = _terms(conn, cid)
        notice = _notice(conn, cid)
        if notice is None:
            raise ApiError(404, "NO_NOTICE", "尚无通知可查询")
        asked = body.get("notice_no")
        if asked is not None and int(asked) != int(notice["notice_no"]):
            raise ApiError(409, "NOTICE_NO_MISMATCH",
                           f"只能按原通知号 {notice['notice_no']} 查询，不接受另开新号轰炸。",
                           details={"asked": asked, "original": notice["notice_no"]})
        attempts = [dict(r) for r in conn.execute(
            "SELECT * FROM renewal_attempts WHERE notice_id=? ORDER BY attempt_no", (notice["id"],)).fetchall()]
        latest = attempts[-1] if attempts else None
        return {
            "notice_id": notice["id"], "notice_no": notice["notice_no"], "notice_status": notice["status"],
            "attempts": [{k: a[k] for k in ("id", "attempt_no", "sent_on", "result_on", "receiver_result",
                                            "status", "valid_delivery", "receiver_note")} for a in attempts],
            "latest_result": latest["status"] if latest else None,
            "guidance": ("按原通知号查询；未知状态下不得换号重发轰炸，应在窗口内对原通知补办。"
                         if latest and latest["status"] == "unknown" else
                         "接口已接受/已发出不等于送达，请以对方模拟收件端确认结果为准。"),
        }
    finally:
        conn.close()


def resend_notice(actor: dict[str, Any], cid: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """在窗口内对**原通知号**补办一次发送（拒收/未知后的失败补办，不换号）。"""
    _require(actor, ROLE_OFFICER, ROLE_APPROVER)
    body = body or {}
    on_date = _d(body.get("on_date")) or today()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        terms = _terms(conn, cid)
        notice = _notice(conn, cid)
        if notice is None:
            raise ApiError(409, "NO_NOTICE", "无通知可补办")
        plan = _plan(terms)
        if on_date < _d(plan["window_start"]) or on_date > _d(plan["window_end"]):
            raise ApiError(409, "E_OUTSIDE_WINDOW",
                           f"补办须在窗口内（{plan['window_start']} 至 {plan['window_end']}）。",
                           details={"on_date": _iso(on_date), "window": [plan["window_start"], plan["window_end"]]})
        if notice["status"] == "delivered":
            raise ApiError(409, "ALREADY_DELIVERED", "已有效送达，无需补办")
        attempt = _create_attempt(conn, terms, notice, on_date)
        conn.execute("UPDATE renewal_notices SET status='sent_waiting', updated_at=? WHERE id=?",
                     (now_iso(), notice["id"]))
        add_fact(conn, cid, "renewal_notice_remedy_sent", account_id=actor["id"], side="A",
                 detail={"notice_id": notice["id"], "notice_no": notice["notice_no"],
                         "attempt_id": attempt["id"], "attempt_no": attempt["attempt_no"],
                         "sent_on": _iso(on_date), "scheduled_result_on": attempt["result_on"],
                         "note": "按原通知号补办，不另开新号"}, created_at=now_iso())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"remedy_attempt": {"attempt_id": attempt["id"], "attempt_no": attempt["attempt_no"],
                               "sent_on": _iso(on_date), "scheduled_result_on": attempt["result_on"]},
            "overview": renewal_overview(actor, cid)}


# --------------------------------------------------------------------------- #
# 送达后的恢复合作：须对方另行同意
# --------------------------------------------------------------------------- #
def request_restoration(actor: dict[str, Any], cid: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """已有效送达的不续约不可单方撤回；企业改主意须向对方提出恢复请求。"""
    _require(actor, ROLE_OFFICER, ROLE_APPROVER)
    body = body or {}
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        notice = _notice(conn, cid)
        if notice is None:
            raise ApiError(409, "NO_NOTICE", "无通知")
        if notice["status"] != "delivered":
            raise ApiError(409, "NOT_DELIVERED",
                           "仅在已有效送达后才需要请求恢复；尚未送达的通知可在发件前撤销批准。")
        open_req = conn.execute("SELECT * FROM renewal_restoration_requests WHERE notice_id=? AND status='pending'",
                                (notice["id"],)).fetchone()
        if open_req:
            return {"restoration_request": dict(open_req), "idempotent": True,
                    "overview": renewal_overview(actor, cid)}
        rid = new_id("rr")
        ts = now_iso()
        conn.execute(
            "INSERT INTO renewal_restoration_requests(id,notice_id,contract_id,status,reason,"
            "requested_by,requested_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (rid, notice["id"], cid, "pending", body.get("reason", "企业改变主意，拟继续合作"),
             actor["id"], ts, ts, ts))
        add_fact(conn, cid, "renewal_restoration_requested", account_id=actor["id"], side="A",
                 detail={"notice_id": notice["id"], "request_id": rid,
                         "note": "已送达不续约效力保留，直至对方同意恢复"}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"restoration_request": {"id": rid, "status": "pending",
                                    "reason": body.get("reason", "企业改变主意，拟继续合作")},
            "overview": renewal_overview(actor, cid)}


def respond_restoration(actor: dict[str, Any], cid: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """对方模拟账号对恢复请求作出同意/拒绝；未同意前不续约送达效力继续。"""
    _require(actor, ROLE_COUNTER)
    decision = body.get("decision")
    if decision not in ("agree", "refuse"):
        raise ApiError(422, "VALIDATION", "decision 必须是 agree 或 refuse")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        req = conn.execute("SELECT * FROM renewal_restoration_requests WHERE id=? AND contract_id=?",
                           (rid, cid)).fetchone()
        if req is None:
            raise ApiError(404, "RESTORATION_NOT_FOUND", rid)
        req = dict(req)
        if req["status"] != "pending":
            return {"restoration_request": req, "idempotent": True}
        ts = now_iso()
        notice = _notice_by_id(conn, req["notice_id"])
        if decision == "agree":
            conn.execute("UPDATE renewal_restoration_requests SET status='agreed', responded_by=?, "
                         "responded_at=?, updated_at=? WHERE id=?", (actor["id"], ts, ts, rid))
            conn.execute("UPDATE renewal_notices SET status='restored', updated_at=? WHERE id=?",
                         (ts, notice["id"]))
            conn.execute("UPDATE renewal_decisions SET status='restored_by_agreement', updated_at=? WHERE id=?",
                         (ts, notice["decision_id"]))
            add_fact(conn, cid, "renewal_restoration_agreed", account_id=actor["id"], side="B",
                     detail={"notice_id": notice["id"], "request_id": rid,
                             "note": "对方另行同意恢复合作；已送达不续约被双方合意取代"}, created_at=ts)
        else:
            conn.execute("UPDATE renewal_restoration_requests SET status='refused', responded_by=?, "
                         "responded_at=?, updated_at=? WHERE id=?", (actor["id"], ts, ts, rid))
            add_fact(conn, cid, "renewal_restoration_refused", account_id=actor["id"], side="B",
                     detail={"notice_id": notice["id"], "request_id": rid,
                             "note": "对方不同意恢复；已送达不续约继续有效"}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"restoration_request": {"id": rid, "status": "agreed" if decision == "agree" else "refused"},
            "overview": renewal_overview(actor, cid)}


# --------------------------------------------------------------------------- #
# 结果认定（合约管理员）
# --------------------------------------------------------------------------- #
def _valid_delivery(conn, notice_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM renewal_attempts WHERE notice_id=? AND status='delivered' AND valid_delivery=1 "
        "ORDER BY attempt_no DESC LIMIT 1", (notice_id,)).fetchone()
    return dict(row) if row else None


def adjudicate(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    """合约管理员确认合同最终结果：有效不续 / 已续 / 仍待核，并给业务明确下一步。"""
    _require(actor, ROLE_OFFICER)
    outcome = body.get("outcome")
    if outcome not in (OUTCOME_EFFECTIVE_NON_RENEW, OUTCOME_AUTO_RENEWED, OUTCOME_PENDING):
        raise ApiError(422, "VALIDATION", "outcome 必须是 effective_non_renew / auto_renewed / pending_review")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        terms = _terms(conn, cid)
        notice = _notice(conn, cid)
        decision = _decision(conn, cid)
        valid = _valid_delivery(conn, notice["id"]) if notice else None
        restored = bool(notice and notice["status"] == "restored")
        # 依据校验：有效不续必须有合格送达证据且未被合意恢复
        if outcome == OUTCOME_EFFECTIVE_NON_RENEW:
            if not valid:
                raise ApiError(409, "NO_VALID_DELIVERY",
                               "没有窗口内的合格送达证据，不得认定为有效不续；接口已接受不等于送达。",
                               details={"notice_status": notice["status"] if notice else None})
            if restored:
                raise ApiError(409, "RESTORED_BY_AGREEMENT", "双方已合意恢复合作，不得再认定为有效不续")
        if outcome == OUTCOME_AUTO_RENEWED and valid and not restored:
            raise ApiError(409, "HAS_VALID_DELIVERY",
                           "已存在窗口内合格送达证据，不能认定为自动续约；如双方另有恢复合意请按其处理。",
                           details={"attempt_id": valid["id"]})
        ts = now_iso()
        basis = {
            "valid_delivery": ({k: valid[k] for k in ("id", "attempt_no", "sent_on", "result_on",
                                                      "valid_delivery")} if valid else None),
            "notice_status": notice["status"] if notice else None,
            "restored": restored, "terms_version": int(terms["version"]),
            "window": [terms["window_start_day"], terms["window_end_day"]],
        }
        next_step = {
            OUTCOME_EFFECTIVE_NON_RENEW: "到期日合同不再续约；已归档窗口内送达证据，无需再发通知。",
            OUTCOME_AUTO_RENEWED: "按约定合同自动续约；若仍需不续，需与对方协商或在下一通知窗口重新办理。",
            OUTCOME_PENDING: ("无窗口内合格送达证据，不得视为已送达（接口已接受/未知均不算送达）；"
                              "未在末日取得送达的，合同按约定可能自动续约，需进一步核查模拟收件端并在可行时补办。"),
        }[outcome]
        existing = conn.execute("SELECT * FROM renewal_outcomes WHERE contract_id=?", (cid,)).fetchone()
        if existing:
            conn.execute("UPDATE renewal_outcomes SET outcome=?, adjudged_by=?, adjudged_at=?, basis_json=?, "
                         "next_step=?, updated_at=? WHERE contract_id=?",
                         (outcome, actor["id"], ts, json.dumps(basis, ensure_ascii=False), next_step, ts, cid))
        else:
            conn.execute("INSERT INTO renewal_outcomes(id,contract_id,outcome,adjudged_by,adjudged_at,"
                         "basis_json,next_step,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         (new_id("ro"), cid, outcome, actor["id"], ts,
                          json.dumps(basis, ensure_ascii=False), next_step, ts, ts))
        add_fact(conn, cid, "renewal_outcome_adjudged", account_id=actor["id"], side="A",
                 detail={"outcome": outcome, "basis": basis, "next_step": next_step}, created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return renewal_overview(actor, cid)


# --------------------------------------------------------------------------- #
# 更正：送达判据 / 日历补错（只影响尚未结定动作）
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 更正：送达判据 / 日历补错（只影响尚未结定动作）
# --------------------------------------------------------------------------- #
def set_receiver_script(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    """演示用途：设定模拟收件端后续回执脚本（不改变业务条款版本，不创建任何发送/送达事实）。

    仅影响“尚未发出/尚未回执”的未来尝试；已发出的尝试的判据与回执均已冻结，不受影响。
    """
    _require(actor, ROLE_OFFICER, ROLE_APPROVER)
    script = body.get("receiver_script")
    if script is None:
        script = []
    if not isinstance(script, list):
        raise ApiError(422, "VALIDATION", "receiver_script 必须是数组，如 [\"delivered\",{\"result\":\"refused\"}]")
    for item in script:
        kind = item if isinstance(item, str) else (item or {}).get("result")
        if kind not in ("delivered", "refused", "unknown"):
            raise ApiError(422, "VALIDATION", f"回执类型非法：{kind}（仅 delivered/refused/unknown）")
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        _terms(conn, cid)
        conn.execute("UPDATE renewal_terms SET receiver_script_json=?, updated_at=? WHERE contract_id=?",
                     (json.dumps(script, ensure_ascii=False), now_iso(), cid))
        add_fact(conn, cid, "renewal_receiver_script_set", account_id=actor["id"], side="A",
                 detail={"receiver_script": script,
                         "note": "仅设定未来模拟回执；不改条款版本、不产生发送/送达事实"}, created_at=now_iso())
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return renewal_overview(actor, cid)


def correct_terms(actor: dict[str, Any], cid: str, body: dict[str, Any]) -> dict[str, Any]:
    """更正送达判据或日历（补错）。已发送/已认定的证明保原内容，只提示风险。"""
    _require(actor, ROLE_OFFICER)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _contract(conn, cid)
        terms = _terms(conn, cid)
        ts = now_iso()
        changed: dict[str, Any] = {}
        if body.get("delivery_rule") is not None:
            changed["delivery_rule"] = body["delivery_rule"]
        if body.get("calendar") is not None:
            info = calendar_info(body["calendar"])
            changed["calendar"] = body["calendar"]
            changed["calendar_name"] = info["name"]
        if not changed:
            raise ApiError(422, "VALIDATION", "至少更正一项：delivery_rule 或 calendar")
        new_version = int(terms["version"]) + 1
        sets, vals = [], []
        for k in ("delivery_rule", "calendar"):
            if k in changed:
                sets.append(f"{k}=?")
                vals.append(changed[k])
        conn.execute(f"UPDATE renewal_terms SET {', '.join(sets)}, version=?, updated_at=? WHERE contract_id=?",
                     (*vals, new_version, ts, cid))
        # 只对尚未结定的通知打更正风险标记；已送达/已认定的证明不改写
        notice = _notice(conn, cid)
        outcome = conn.execute("SELECT * FROM renewal_outcomes WHERE contract_id=?", (cid,)).fetchone()
        flagged = False
        if notice and not outcome and notice["status"] not in ("cancelled_before_send", "restored"):
            conn.execute("UPDATE renewal_notices SET risk_criteria_changed=1, updated_at=? WHERE id=?",
                         (ts, notice["id"]))
            flagged = True
        add_fact(conn, cid, "renewal_terms_corrected", account_id=actor["id"], side="A",
                 detail={"changes": changed, "new_version": new_version,
                         "affected_undecided_notice": flagged,
                         "note": "更正只影响尚未结定动作并提示已发风险；历史送达证明保原判据内容"},
                 created_at=ts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return renewal_overview(actor, cid)


# --------------------------------------------------------------------------- #
# 汇总视图
# --------------------------------------------------------------------------- #
def _shape_decision(conn, d: dict[str, Any] | None) -> dict[str, Any] | None:
    if not d:
        return None
    out = dict(d)
    from .services import account_name_map
    names = account_name_map(conn)
    out["decided_by_name"] = names.get(out.get("decided_by"), out.get("decided_by"))
    out["approved_by_name"] = names.get(out.get("approved_by") or "", "")
    out.pop("criteria_json", None)
    return out


def _shape_notice(conn, n: dict[str, Any] | None) -> dict[str, Any] | None:
    if not n:
        return None
    out = dict(n)
    out["strategy_label"] = STRATEGY_LABEL.get(n.get("send_strategy"), n.get("send_strategy"))
    out.pop("criteria_json", None)
    attempts = [dict(r) for r in conn.execute(
        "SELECT * FROM renewal_attempts WHERE notice_id=? ORDER BY attempt_no", (n["id"],)).fetchall()]
    out["attempts"] = [{k: a[k] for k in ("id", "attempt_no", "sent_on", "result_on", "receiver_result",
                                          "status", "valid_delivery", "receiver_note", "terms_version")}
                       for a in attempts]
    out["valid_delivery_attempt"] = next(
        (a["id"] for a in attempts if a["status"] == "delivered" and a["valid_delivery"]), None)
    return out


def renewal_overview(actor: dict[str, Any], cid: str) -> dict[str, Any]:
    conn = connect()
    try:
        contract = _contract(conn, cid)
        trow = conn.execute("SELECT * FROM renewal_terms WHERE contract_id=?", (cid,)).fetchone()
        terms = dict(trow) if trow else None
        plan = _plan(terms) if terms else None
        decision = _shape_decision(conn, _decision(conn, cid))
        notice = _shape_notice(conn, _notice(conn, cid))
        rest = conn.execute(
            "SELECT * FROM renewal_restoration_requests WHERE contract_id=? ORDER BY rowid DESC", (cid,)).fetchall()
        restorations = [dict(r) for r in rest]
        orow = conn.execute("SELECT * FROM renewal_outcomes WHERE contract_id=?", (cid,)).fetchone()
        outcome = dict(orow) if orow else None
        if outcome:
            try:
                outcome["basis"] = json.loads(outcome.get("basis_json") or "{}")
            except json.JSONDecodeError:
                outcome["basis"] = {}
            outcome.pop("basis_json", None)
        role = actor["role"]
        visible = {
            "view": "renewal",
            "role": role,
            "contract": {k: contract[k] for k in ("id", "code", "title", "party_a", "party_b", "status")},
            "terms": terms,
            "plan": plan,
            "decision": decision,
            "notice": notice,
            "restoration_requests": restorations,
            "outcome": outcome,
            "strategy_default": STRATEGY_EARLY,
            "strategy_label": STRATEGY_LABEL,
            "calendars": {k: {"name": v["name"], "short": v["short"]} for k, v in CALENDARS.items()},
            "boundary_notice": "一旦有效送达，不续约不可单方撤回；需对方另行同意恢复。接口已接受不等于送达。",
        }
        # 对方模拟端可见通知与送达状态、恢复请求（不含内部批准依据等私域细节）
        if role == ROLE_COUNTER:
            visible["decision"] = {"intent": decision["intent"], "status": decision["status"],
                                   "decided_on": decision["decided_on"]} if decision else None
        return visible
    finally:
        conn.close()


def renewal_terms_for(conn, cid: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM renewal_terms WHERE contract_id=?", (cid,)).fetchone()
    return dict(row) if row else None


def renewal_badge(cid: str) -> dict[str, Any]:
    """列表页/总览用的轻量状态（不抛异常）。"""
    conn = connect()
    try:
        trow = conn.execute("SELECT * FROM renewal_terms WHERE contract_id=?", (cid,)).fetchone()
        if not trow:
            return {"has_terms": False}
        notice = _notice(conn, cid)
        decision = _decision(conn, cid)
        orow = conn.execute("SELECT * FROM renewal_outcomes WHERE contract_id=?", (cid,)).fetchone()
        return {
            "has_terms": True,
            "expiry_date": trow["expiry_date"],
            "notice_status": notice["status"] if notice else None,
            "intent": decision["intent"] if decision else None,
            "decision_status": decision["status"] if decision else None,
            "outcome": orow["outcome"] if orow else None,
        }
    finally:
        conn.close()
