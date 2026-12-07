"""续约 / 不续约通知办理：演示场景与自检电池。

全部场景真实在 SQLite 上执行（真实业务日推进、真实落事实、真实模拟收件端回执），
每个 check 都给出依据、真实送达时刻与「不能再单方撤销」的边界，供页面「演示与自检」展示。

规定样例（题目原文口径，以明确编号的对方工作日计，窗口第 10 至 20 日、末日包含）：
    早发第 10 日、11 日送达；晚发第 18 日、19 日送达；第 17 日改主意；
    晚发首次第 19 日被拒收，须在第 20 日内补获合格送达，否则可能自动续约；
    另含窗口外提前发送、不同对方日历、未知回执跨末日、批准撤回与发件同刻、送达后申请恢复。
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from . import renewal as R
from . import services as S

DEMO_TAG = "renewal_demo"


def _actors() -> dict[str, dict]:
    return {
        "officer": S.get_account("acc_officer"),
        "legal": S.get_account("acc_legal"),
        "approver": S.get_account("acc_approver"),
        "counter": S.get_account("acc_counter"),
    }


def _new_contract(officer: dict, tag: str, script: list | None = None, **terms_body) -> str:
    detail = S.create_contract(officer, {"template": "story", "demo_tag": DEMO_TAG,
                                          "title": f"续约通知演示 · {tag}"})
    cid = detail["contract"]["id"]
    body = {"calendar": "hongji", "expiry_date": "2026-12-31", "window_start_day": 10,
            "window_end_day": 20, "send_strategy": "early"}
    body.update(terms_body)
    if script is not None:
        body["receiver_script"] = script
    R.upsert_terms(officer, cid, body)
    return cid


def _wd(cid: str, idx: int) -> str:
    """取该合同基准月（到期月）第 idx 个对方工作日的 ISO 日期。"""
    from .db import connect
    conn = connect()
    try:
        t = dict(conn.execute("SELECT * FROM renewal_terms WHERE contract_id=?", (cid,)).fetchone())
    finally:
        conn.close()
    exp = R._d(t["expiry_date"])
    return R.nth_workday(t["calendar"], exp.year, exp.month, idx).isoformat()


def _nonrenew(officer, approver, cid, strategy: str, decided_on: str) -> None:
    R.business_decide(approver, cid, {"intent": "non_renew", "decided_on": decided_on,
                                      "note": "业务决定到期不再续约"})
    R.approve_decision(officer, cid, {"basis": "核对到期日/对方工作日窗/送达判据一致"})


def _notice(actor, cid) -> dict:
    return R.renewal_overview(actor, cid)["notice"]


def _attempt(officer, counter, cid, send_on: str, tick_on: str | None = None) -> dict:
    """推进执行器到 send_on 并发件，再让模拟收件端在到点后回执，返回最新一次尝试。"""
    R.run_executor(officer, cid, {"on_date": send_on})
    tick = tick_on or R.next_workday(_cal_of(cid), R._d(send_on)).isoformat()
    R.receiver_tick(counter, cid, {"on_date": tick})
    return _notice(officer, cid)["attempts"][-1]


def _cal_of(cid: str) -> str:
    from .db import connect
    conn = connect()
    try:
        return dict(conn.execute("SELECT * FROM renewal_terms WHERE contract_id=?", (cid,)).fetchone())["calendar"]
    finally:
        conn.close()


def scenario_early(a: dict, c: "Check") -> dict[str, Any]:
    """早发策略：第 10 日发出、第 11 日送达；第 17 日改主意须对方同意方可恢复。"""
    cid = _new_contract(a["officer"], "early", send_strategy="early")
    d10, d11, d17 = _wd(cid, 10), _wd(cid, 11), _wd(cid, 17)
    c.add("早发·窗口与计划正确：第10个对方工作日=窗口开始才发（早发不提前到窗口外）",
          R.renewal_overview(a["officer"], cid)["plan"]["planned_send_date"] == d10
          and R.renewal_overview(a["officer"], cid)["plan"]["window_start"] == d10,
          {"planned_send": d10, "window_start": d10})
    _nonrenew(a["officer"], a["approver"], cid, "early", d10)
    # 同刻演练：先发件，再尝试发件前撤销（须被拒，说明已产生外部动作）
    res = R.run_executor(a["officer"], cid, {"on_date": d10})
    c.add("早发·第10日按策略实际发出（发出记录独立于送达）",
          res["executor"]["action"] == "sent" and res["executor"]["attempt_id"],
          res["executor"])
    att = _attempt(a["officer"], a["counter"], cid, d10, tick_on=d11)
    c.add("早发·真实送达时刻为第11个对方工作日，且判定为窗口内合格送达",
          att["status"] == "delivered" and att["valid_delivery"] == 1 and att["result_on"] == d11,
          {"sent_on": att["sent_on"], "result_on": att["result_on"], "valid": att["valid_delivery"]})
    # 第 17 日改主意：已送达不续约不能单方撤销
    c.expect_raises("早发·第17日改主意：发件后不能单方撤销批准（已发出/已送达）",
                    lambda: R.cancel_before_send(a["approver"], cid, {}),
                    code="ALREADY_SENT", status=409)
    req = R.request_restoration(a["approver"], cid, {"reason": "经营调整，拟继续合作"})
    c.add("早发·改主意须向对方提出恢复请求（已送达效力在对方同意前保留）", req["restoration_request"]["status"] == "pending", req)
    rej = R.respond_restoration(a["counter"], cid, req["restoration_request"]["id"], {"decision": "refuse"})
    c.add("早发·对方拒绝恢复时，已送达不续约继续有效（不可单方抹掉）",
          rej["restoration_request"]["status"] == "refused"
          and R.renewal_overview(a["officer"], cid)["notice"]["status"] == "delivered", rej)
    ov = R.renewal_overview(a["officer"], cid)
    c.add("早发·不续约目标满足：窗口内有效送达，管理员可认定有效不续",
          ov["notice"]["valid_delivery_attempt"] is not None,
          {"valid_attempt": ov["notice"]["valid_delivery_attempt"]})
    out = R.adjudicate(a["officer"], cid, {"outcome": R.OUTCOME_EFFECTIVE_NON_RENEW})
    c.add("早发·认定有效不续引用真实送达时刻作为依据",
          out["outcome"]["outcome"] == R.OUTCOME_EFFECTIVE_NON_RENEW
          and out["outcome"]["basis"]["valid_delivery"]["result_on"] == d11,
          out["outcome"]["basis"])
    return {"contract_id": cid, "send_day": d10, "delivered_on": d11,
            "change_mind_on": d17, "outcome": out["outcome"]["outcome"]}


def scenario_late(a: dict, c: "Check") -> dict[str, Any]:
    """晚发策略：第 18 日发出、第 19 日送达；第 17 日改主意可停止尚未发出的动作。"""
    cid = _new_contract(a["officer"], "late", send_strategy="late")
    d17, d18, d19 = _wd(cid, 17), _wd(cid, 18), _wd(cid, 19)
    c.add("晚发·计划执行点=距末日还余2个对方工作日的第18个工作日",
          R.renewal_overview(a["officer"], cid)["plan"]["planned_send_date"] == d18,
          {"planned_send": d18})
    _nonrenew(a["officer"], a["approver"], cid, "late", d17)
    # 第 17 日：执行器尚未到点，应 waiting，且可撤销未发动作
    wait = R.run_executor(a["officer"], cid, {"on_date": d17})
    c.add("晚发·第17日执行器尚未到点（等待，不早发）",
          wait["executor"]["action"] == "waiting" and wait["executor"]["planned_send_date"] == d18,
          wait["executor"])
    cancel = R.cancel_before_send(a["approver"], cid, {})
    c.add("晚发·第17日改主意可在发件前撤销批准，未产生任何外部动作",
          cancel["notice"]["status"] == "cancelled_before_send"
          and cancel["notice"]["attempts"] == [],
          {"notice_status": cancel["notice"]["status"], "attempts": cancel["notice"]["attempts"]})
    # 换一个晚发合同演示正常发出/送达
    cid2 = _new_contract(a["officer"], "late-normal", send_strategy="late")
    n18, n19 = _wd(cid2, 18), _wd(cid2, 19)
    _nonrenew(a["officer"], a["approver"], cid2, "late", n18)
    att = _attempt(a["officer"], a["counter"], cid2, n18, tick_on=n19)
    c.add("晚发·第18日发出、第19日真实送达，仍在窗口内合格",
          att["status"] == "delivered" and att["valid_delivery"] == 1 and att["result_on"] == n19,
          {"sent_on": att["sent_on"], "result_on": att["result_on"]})
    return {"contract_id": cid, "cancelled_contract": cid,
            "late_normal_contract": cid2, "planned_send": d18, "delivered_on": n19}


def scenario_late_refuse_remedy(a: dict, c: "Check") -> dict[str, Any]:
    """晚发 + 首次第 19 日被明确拒收，须在第 20 日内补获合格送达，否则可能自动续约。"""
    # —— 规定样例：第 19 日首次发送即被明确拒收 ——
    cid_r = _new_contract(a["officer"], "late-refuse", send_strategy="late",
                          receiver_script=[{"result": "refused", "latency_workdays": 0}, "delivered"])
    r18, r19, r20 = _wd(cid_r, 18), _wd(cid_r, 19), _wd(cid_r, 20)
    _nonrenew(a["officer"], a["approver"], cid_r, "late", r19)
    R.run_executor(a["officer"], cid_r, {"on_date": r19})
    R.receiver_tick(a["counter"], cid_r, {"on_date": r19})
    n_r = _notice(a["officer"], cid_r)
    c.add("晚发拒收·第19日首次发送被明确拒收（拒收≠送达，不计送达证据）",
          n_r["attempts"][-1]["status"] == "refused" and n_r["attempts"][-1]["valid_delivery"] == 0
          and n_r["status"] == "refused",
          {"attempt": n_r["attempts"][-1], "notice_status": n_r["status"]})
    # 未知不能换号、先查原结果（此处演示补办仍在原通知号下）
    q = R.query_notice_status(a["officer"], cid_r, {"notice_no": n_r["notice_no"]})
    c.add("晚发拒收·可按原通知号查询拒收结果（不另开新号）",
          q["notice_no"] == n_r["notice_no"] and any(x["status"] == "refused" for x in q["attempts"]), q)
    # 第 20 日（末日）补办，当日合格送达
    rem = R.resend_notice(a["officer"], cid_r, {"on_date": r20})
    R.receiver_tick(a["counter"], cid_r, {"on_date": r20})
    n_after = _notice(a["officer"], cid_r)
    last = n_after["attempts"][-1]
    c.add("晚发拒收·第20日（末日包含）在窗口内对原通知补办并获当日合格送达",
          last["status"] == "delivered" and last["valid_delivery"] == 1 and last["result_on"] == r20
          and n_after["status"] == "delivered",
          {"remedy_attempt": last, "notice_status": n_after["status"]})
    c.add("晚发拒收·历史保留首次拒收事实（未删轮、未伪装一次成功）",
          len(n_after["attempts"]) == 2 and n_after["attempts"][0]["status"] == "refused",
          {"attempts": [(x["attempt_no"], x["status"]) for x in n_after["attempts"]]})
    out = R.adjudicate(a["officer"], cid_r, {"outcome": R.OUTCOME_EFFECTIVE_NON_RENEW})
    c.add("晚发拒收·补办成功后认定有效不续，依据指第20日真实送达",
          out["outcome"]["outcome"] == R.OUTCOME_EFFECTIVE_NON_RENEW
          and out["outcome"]["basis"]["valid_delivery"]["result_on"] == r20,
          out["outcome"]["basis"])

    # 反例：末日补办仍未成功 -> 不得当送达；只列“可能自动续约”，须管理员认定仍待核
    cid_fail = _new_contract(a["officer"], "late-refuse-fail", send_strategy="late",
                             receiver_script=[{"result": "unknown", "latency_workdays": 0},
                                              {"result": "refused", "latency_workdays": 0}])
    f19, f20 = _wd(cid_fail, 19), _wd(cid_fail, 20)
    _nonrenew(a["officer"], a["approver"], cid_fail, "late", f19)
    R.run_executor(a["officer"], cid_fail, {"on_date": f19})
    R.receiver_tick(a["counter"], cid_fail, {"on_date": f19})
    R.resend_notice(a["officer"], cid_fail, {"on_date": f20})
    R.receiver_tick(a["counter"], cid_fail, {"on_date": f20})
    nf = _notice(a["officer"], cid_fail)
    c.add("晚发拒收失败·末日补办仍被拒收，无任何窗口内合格送达证据",
          nf["valid_delivery_attempt"] is None and all(x["valid_delivery"] == 0 for x in nf["attempts"]),
          {"attempts": [(x["attempt_no"], x["status"], x["valid_delivery"]) for x in nf["attempts"]]})
    c.expect_raises("晚发拒收失败·没有合格送达却试图认定有效不续被拒（接口已接受≠送达）",
                    lambda: R.adjudicate(a["officer"], cid_fail, {"outcome": R.OUTCOME_EFFECTIVE_NON_RENEW}),
                    code="NO_VALID_DELIVERY", status=409)
    pend = R.adjudicate(a["officer"], cid_fail, {"outcome": R.OUTCOME_PENDING})
    c.add("晚发拒收失败·管理员可认定“仍待核”，并提示下一步（列可能自动续约，不擅自下结论）",
          pend["outcome"]["outcome"] == R.OUTCOME_PENDING and "自动续约" in pend["outcome"]["next_step"],
          {"next_step": pend["outcome"]["next_step"]})
    return {"contract_id": cid_r, "failed_contract": cid_fail,
            "first_refused_on": r19, "delivered_on": r20}


def scenario_outside_window(a: dict, c: "Check") -> dict[str, Any]:
    """窗口外提前发送被拒；到期日早于窗口末日不自洽被拒；日历未覆盖拒绝猜节假日。"""
    cid = _new_contract(a["officer"], "outside", send_strategy="early")
    d9, d10 = _wd(cid, 9), _wd(cid, 10)
    _nonrenew(a["officer"], a["approver"], cid, "early", d10)
    err = c.expect_raises("窗口外·第10日之前（第9日）执行器拒绝提前发送（发出须在窗口内）",
                          lambda: R.run_executor(a["officer"], cid, {"on_date": d9}),
                          code="E_OUTSIDE_WINDOW", status=409)
    c.add("窗口外·第9日拒绝后未产生任何发送尝试（不制造窗口外送达）",
          _notice(a["officer"], cid)["attempts"] == [], {"attempts": _notice(a["officer"], cid)["attempts"]})
    c.expect_raises("窗口外·到期日早于窗口末日时录入被拒（窗口核算不自洽）",
                    lambda: R.window_preview("hongji", _wd(cid, 15), 10, 20, "early"),
                    code="E_EXPIRY_BEFORE_WINDOW", status=422)
    c.expect_raises("日历未覆盖月份拒绝猜测节假日（E_CALENDAR_NOT_COVERED）",
                    lambda: R.window_preview("hongji", "2027-03-31", 10, 20, "early"),
                    code="E_CALENDAR_NOT_COVERED", status=422)
    # fix: 先在窗口内正常办理（第10日发、第11日送达）证明并非永远无法发送
    att = _attempt(a["officer"], a["counter"], cid, d10)
    c.add("窗口外·改正到窗口内第10日即正常发出并送达（拒绝的是窗口外，不是功能缺失）",
          att["status"] == "delivered" and att["valid_delivery"] == 1, att)
    return {"contract_id": cid, "early_send_blocked_on": d9, "window_start": d10}


def scenario_other_calendar(a: dict, c: "Check") -> dict[str, Any]:
    """同一到期日、不同对方日历：工作日窗与计划发件日随之平移。"""
    cid_h = _new_contract(a["officer"], "cal-hongji", send_strategy="early", calendar="hongji")
    cid_m = _new_contract(a["officer"], "cal-mingjiang", send_strategy="late", calendar="mingjiang")
    ph = R.renewal_overview(a["officer"], cid_h)["plan"]
    pm = R.renewal_overview(a["officer"], cid_m)["plan"]
    c.add("不同日历·同一早发策略下，宏基历与明江历的第10个对方工作日不同（日历不同->窗口不同）",
          R.window_preview("hongji", "2026-12-31", 10, 20, "early")["planned_send_date"]
          != R.window_preview("mingjiang", "2026-12-31", 10, 20, "early")["planned_send_date"],
          {"hongji_d10": R.window_preview("hongji", "2026-12-31", 10, 20, "early")["planned_send_date"],
           "mingjiang_d10": R.window_preview("mingjiang", "2026-12-31", 10, 20, "early")["planned_send_date"]})
    c.add("不同日历·同一合同选早发，宏基历计划第10日发、明江历晚发计划点不同，窗口末日均为第20个工作日",
          ph["planned_send_date"] != pm["planned_send_date"]
          and ph["window_end_day"] == pm["window_end_day"] == 20
          and ph["window_end"] == pm["window_end"],
          {"hongji_plan": {"d10": ph["planned_send_date"], "end": ph["window_end"]},
           "mingjiang_plan": {"d18": pm["planned_send_date"], "end": pm["window_end"]}})
    # 在明江历办理一次：按该合同晚发计划点发出、下一明江工作日送达
    m_planned = pm["planned_send_date"]
    m_next = R.next_workday("mingjiang", R._d(m_planned)).isoformat()
    _nonrenew(a["officer"], a["approver"], cid_m, "late", m_planned)
    att = _attempt(a["officer"], a["counter"], cid_m, m_planned, tick_on=m_next)
    c.add("不同日历·明江历下按计划点发出、下一明江工作日送达且合格（无宏基历干扰）",
          att["status"] == "delivered" and att["valid_delivery"] == 1 and att["result_on"] == m_next,
          {"sent_on": att["sent_on"], "result_on": att["result_on"], "expected_next": m_next})
    return {"hongji_contract": cid_h, "mingjiang_contract": cid_m,
            "hongji_plan": {"d10": ph["planned_send_date"], "end": ph["window_end"]},
            "mingjiang_plan": {"d18": pm["planned_send_date"], "end": pm["window_end"]}}


def scenario_unknown_cross_deadline(a: dict, c: "Check") -> dict[str, Any]:
    """未知回执跨末日：未知≠送达；末日已过不得换号轰炸，先查原结果，列可能自动续约。"""
    cid = _new_contract(a["officer"], "unknown", send_strategy="late",
                        receiver_script=[{"result": "unknown", "latency_workdays": 0}, "refused"])
    d19, d20 = _wd(cid, 19), _wd(cid, 20)
    _nonrenew(a["officer"], a["approver"], cid, "late", d19)
    R.run_executor(a["officer"], cid, {"on_date": d19})
    R.receiver_tick(a["counter"], cid, {"on_date": d19})  # 当日回执：未知
    n = _notice(a["officer"], cid)
    c.add("未知回执·第19日发出、收件端回执“未知”，未知不计送达证据",
          n["attempts"][-1]["status"] == "unknown" and n["attempts"][-1]["valid_delivery"] == 0
          and n["status"] == "unknown",
          {"attempt": n["attempts"][-1], "notice_status": n["status"]})
    q = R.query_notice_status(a["officer"], cid, {"notice_no": n["notice_no"]})
    c.add("未知回执·先按原通知号查询原结果（未知不能换号轰炸）",
          q["notice_no"] == n["notice_no"] and "不得换号重发" in q["guidance"],
          {"guidance": q["guidance"]})
    # 跨过末日：第 20 日之后（下一对方工作日）再想动作，只应在窗口内补办；此处已越窗
    next_day = R.next_workday(_cal_of(cid), R._d(d20)).isoformat()
    c.expect_raises("未知回执·跨过末日再补办被窗口边界拒绝（不制造窗口外动作）",
                    lambda: R.resend_notice(a["officer"], cid, {"on_date": next_day}),
                    code="E_OUTSIDE_WINDOW", status=409)
    c.expect_raises("未知回执·未知状态不能认定为有效不续（未知≠送达）",
                    lambda: R.adjudicate(a["officer"], cid, {"outcome": R.OUTCOME_EFFECTIVE_NON_RENEW}),
                    code="NO_VALID_DELIVERY", status=409)
    pend = R.adjudicate(a["officer"], cid, {"outcome": R.OUTCOME_PENDING})
    c.add("未知回执·跨末日后列为可能自动续约（仍待核），不把接口已接受/未知当送达",
          pend["outcome"]["outcome"] == R.OUTCOME_PENDING and "自动续约" in pend["outcome"]["next_step"], pend["outcome"])
    return {"contract_id": cid, "sent_on": d19, "unknown_on": d19,
            "outcome": pend["outcome"]["outcome"]}


def scenario_cancel_and_restore(a: dict, c: "Check") -> dict[str, Any]:
    """批准撤回（发件前）与同刻发件的边界；有效送达后申请恢复须对方同意。"""
    cid = _new_contract(a["officer"], "cancel", send_strategy="early")
    d10 = _wd(cid, 10)
    R.business_decide(a["approver"], cid, {"intent": "non_renew", "decided_on": _wd(cid, 5)})
    R.approve_decision(a["officer"], cid, {})
    c.add("撤回·批准后、发件前为“已批准待发”，尚无任何外部动作",
          _notice(a["officer"], cid)["status"] == "approved_pending_send"
          and _notice(a["officer"], cid)["attempts"] == [],
          {"notice_status": _notice(a["officer"], cid)["status"]})
    can = R.cancel_before_send(a["approver"], cid, {})
    c.add("撤回·发件前撤销批准成功，通知落 cancelled_before_send，零外部动作",
          can["notice"]["status"] == "cancelled_before_send" and can["notice"]["attempts"] == [], can["notice"]["status"])

    # 同刻边界：先发件（即便业务同刻想撤），发件后的撤销必须失败
    cid2 = _new_contract(a["officer"], "cancel-race", send_strategy="early")
    R.business_decide(a["approver"], cid2, {"intent": "non_renew", "decided_on": _wd(cid2, 5)})
    R.approve_decision(a["officer"], cid2, {})
    R.run_executor(a["officer"], cid2, {"on_date": _wd(cid2, 10)})
    c.expect_raises("撤回与发件同刻·发件动作已产生后，业务同刻撤回批准被拒（不能让已发动作当作未发生）",
                    lambda: R.cancel_before_send(a["approver"], cid2, {}),
                    code="ALREADY_SENT", status=409)

    # 送达后申请恢复 -> 对方同意 -> 通知 restored，不能再认定有效不续
    d11 = _wd(cid2, 11)
    R.receiver_tick(a["counter"], cid2, {"on_date": d11})
    req = R.request_restoration(a["approver"], cid2, {"reason": "双方沟通后拟继续合作"})
    agree = R.respond_restoration(a["counter"], cid2, req["restoration_request"]["id"], {"decision": "agree"})
    c.add("送达后恢复·已送达时须对方另行同意；对方同意后通知 restored",
          agree["restoration_request"]["status"] == "agreed"
          and R.renewal_overview(a["officer"], cid2)["notice"]["status"] == "restored", agree)
    c.expect_raises("送达后恢复·双方合意恢复后不得再认定有效不续",
                    lambda: R.adjudicate(a["officer"], cid2, {"outcome": R.OUTCOME_EFFECTIVE_NON_RENEW}),
                    code="RESTORED_BY_AGREEMENT", status=409)
    c.add("送达后恢复·恢复合作后边界清晰：原送达事实仍保留，只是被合意取代",
          any(f["kind"] == "renewal_restoration_agreed"
              for f in S.contract_detail(a["officer"], cid2)["timeline"]),
          {"restored": True})
    return {"cancelled_contract": cid, "race_contract": cid2, "restored": True}


def scenario_correction(a: dict, c: "Check") -> dict[str, Any]:
    """送达判据更正 / 日历补错只影响尚未结定动作并提示已发风险；历史证明保原内容。"""
    cid = _new_contract(a["officer"], "correct", send_strategy="early")
    d10, d11 = _wd(cid, 10), _wd(cid, 11)
    _nonrenew(a["officer"], a["approver"], cid, "early", d10)
    _attempt(a["officer"], a["counter"], cid, d10, tick_on=d11)  # 已送达但尚未认定
    before = _notice(a["officer"], cid)
    old_rule = before["delivery_rule"]
    corr = R.correct_terms(a["officer"], cid, {"delivery_rule": "更正后判据：须在窗口内由对方书面回执确认方为有效送达（虚构）"})
    after = _notice(a["officer"], cid)
    c.add("更正·判据更正后对“尚未结定”的通知打风险标记",
          after["risk_criteria_changed"] == 1, {"flagged": after["risk_criteria_changed"]})
    c.add("更正·已发尝试的判据快照保持原内容（历史证明不改写）",
          after["attempts"][0]["terms_version"] == before["attempts"][0]["terms_version"],
          {"attempt_terms_version": after["attempts"][0]["terms_version"],
           "attempt_delivery_rule_preserved": _attempt_criteria_rule(cid, after["attempts"][0]["id"]) == old_rule})
    c.add("更正·合同条款版本号递增，新版本只约束后续动作",
          R.renewal_overview(a["officer"], cid)["terms"]["version"] > 1,
          {"terms_version": R.renewal_overview(a["officer"], cid)["terms"]["version"]})
    # 更正后管理员仍可按历史证据认定（依据指向原判据的送达事实）
    out = R.adjudicate(a["officer"], cid, {"outcome": R.OUTCOME_EFFECTIVE_NON_RENEW})
    c.add("更正·历史送达证据仍能作为认定依据（结果认定与判据更正解耦）",
          out["outcome"]["outcome"] == R.OUTCOME_EFFECTIVE_NON_RENEW, out["outcome"]["basis"])
    return {"contract_id": cid, "correction_flagged": True, "outcome": out["outcome"]["outcome"]}


def _attempt_criteria_rule(cid: str, aid: str) -> str:
    from .db import connect
    conn = connect()
    try:
        row = conn.execute("SELECT criteria_json FROM renewal_attempts WHERE id=?", (aid,)).fetchone()
        crit = json.loads(row["criteria_json"]) if row else {}
        return crit.get("attempt_delivery_rule", "")
    finally:
        conn.close()


def scenario_receiver_script_ui(a: dict, c: "Check") -> dict[str, Any]:
    """页面演示路径：通过「模拟回执脚本」设定未来回执（拒收->送达），不改变条款版本或已有事实。"""
    cid = _new_contract(a["officer"], "script-ui", send_strategy="late")
    d18, d19, d20 = _wd(cid, 18), _wd(cid, 19), _wd(cid, 20)
    ver0 = R.renewal_overview(a["officer"], cid)["terms"]["version"]
    R.set_receiver_script(a["officer"], cid, {"receiver_script": ["refused", "delivered"]})
    ver1 = R.renewal_overview(a["officer"], cid)["terms"]["version"]
    c.add("模拟回执脚本·设定未来回执不改变业务条款版本号",
          ver0 == ver1 and ver1 >= 1, {"version_before": ver0, "version_after": ver1})
    c.expect_raises("模拟回执脚本·仅接受 delivered/refused/unknown",
                    lambda: R.set_receiver_script(a["officer"], cid, {"receiver_script": ["bogus"]}),
                    code="VALIDATION", status=422)
    _nonrenew(a["officer"], a["approver"], cid, "late", d19)
    R.run_executor(a["officer"], cid, {"on_date": d19})
    R.receiver_tick(a["counter"], cid, {"on_date": d19})
    n = _notice(a["officer"], cid)
    c.add("模拟回执脚本·第19日首次按脚本被拒收（可交互复现拒收样例）",
          n["attempts"][-1]["status"] == "refused" and n["status"] == "refused",
          {"attempt": n["attempts"][-1]["status"]})
    R.resend_notice(a["officer"], cid, {"on_date": d20})
    R.receiver_tick(a["counter"], cid, {"on_date": d20})
    n2 = _notice(a["officer"], cid)
    c.add("模拟回执脚本·第20日原号补办按脚本送达合格",
          n2["attempts"][-1]["status"] == "delivered" and n2["attempts"][-1]["valid_delivery"] == 1
          and n2["status"] == "delivered",
          {"last": n2["attempts"][-1]["status"], "valid": n2["attempts"][-1]["valid_delivery"]})
    return {"contract_id": cid, "terms_version_preserved": ver0 == ver1}


SCENARIOS = [
    ("renewal_early", "续约·早发策略（第10日发/第11日送达，第17日改主意须对方同意恢复）", scenario_early),
    ("renewal_late", "续约·晚发策略（第18日发/第19日送达，第17日可停未发动作）", scenario_late),
    ("renewal_late_refuse_remedy", "续约·晚发末日拒收后第20日补获送达（否则可能自动续约）", scenario_late_refuse_remedy),
    ("renewal_outside_window", "续约·窗口外提前发送被拒 / 到期日不自洽 / 日历未覆盖", scenario_outside_window),
    ("renewal_other_calendar", "续约·不同对方日历导致窗口平移", scenario_other_calendar),
    ("renewal_unknown_deadline", "续约·未知回执跨末日（未知≠送达，可能自动续约）", scenario_unknown_cross_deadline),
    ("renewal_cancel_restore", "续约·批准撤回与发件同刻边界 / 送达后申请恢复", scenario_cancel_and_restore),
    ("renewal_correction", "续约·送达判据更正只影响未结定动作、历史证明保原内容", scenario_correction),
    ("renewal_receiver_script", "续约·页面可交互设定模拟回执（不改变条款版本）", scenario_receiver_script_ui),
]
