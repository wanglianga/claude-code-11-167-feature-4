"""FastAPI 入口：建设企业合同条款协商平台。

- /api/* 为 JSON 业务接口（本地模拟账号，X-Account-Id 标识当前会话）
- 前端构建产物 frontend/dist 存在时由本进程托管（Docker / 生产式本地验证）
- 开发模式可用 Vite 5173 并把 /api 代理到 8000
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import services as S
from . import renewal as R
from .db import ACCOUNTS_SEED, PROJECT_ROOT, init_db
from .verifier import run_one, run_verification

app = FastAPI(
    title="建设企业合同条款协商平台 API",
    description="稳定条款身份 / 显式引用与具名变量 / 整稿与变更包双规范交换 / 内部法务私域 / 双方同稿接受快照绑定；"
                "并含到期自动续约的不续约通知办理（工作日窗核算、送达判据与模拟收件端）。"
                "条款内容均为虚构商业约定，不推断真实法律效力，不调用电子签服务，不接真实邮件。",
    version="1.1.0",
)


@app.on_event("startup")
def _startup() -> None:
    init_db(seed_story=True)


# --------------------------------------------------------------------------- #
# 异常处理
# --------------------------------------------------------------------------- #
@app.exception_handler(S.ApiError)
async def api_error_handler(_request: Request, exc: S.ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status,
                       content={"ok": False, "error": {"code": exc.code, "message": exc.message,
                                                        "details": exc.details}})


# --------------------------------------------------------------------------- #
# 认证（本地模拟：账号固定，密码 demo1234，前端保存 account_id 并回传）
# --------------------------------------------------------------------------- #
def _actor(x_account_id: str | None) -> dict[str, Any]:
    return S.get_account(x_account_id)


class LoginBody(BaseModel):
    username: str
    password: str


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "construction-contract-negotiation", "spec": "cc-contract-exchange/1.0"}


@app.get("/api/accounts")
def accounts() -> dict[str, Any]:
    return {"accounts": [{"id": a["id"], "username": a["username"], "display_name": a["display_name"],
                          "role": a["role"], "org": a["org"], "password_hint": "demo1234"}
                         for a in ACCOUNTS_SEED]}


@app.post("/api/auth/login")
def login(body: LoginBody) -> dict[str, Any]:
    from .db import connect
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM accounts WHERE username=?", (body.username.strip(),)).fetchone()
    finally:
        conn.close()
    if row is None or row["password"] != body.password:
        raise S.ApiError(401, "LOGIN_FAILED", "用户名或密码错误（演示账号密码均为 demo1234）")
    return {"account": dict(row)}


@app.get("/api/me")
def me(x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return {"account": _actor(x_account_id)}


# --------------------------------------------------------------------------- #
# 合同
# --------------------------------------------------------------------------- #
@app.get("/api/contracts")
def list_contracts(x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    actor = _actor(x_account_id)
    return {"contracts": S.list_contracts(actor)}


class CreateContractBody(BaseModel):
    title: str | None = None
    code: str | None = None
    template: str = "story"
    party_a: str | None = None
    party_b: str | None = None
    demo_tag: str | None = None


@app.post("/api/contracts")
def create_contract(body: CreateContractBody, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    actor = _actor(x_account_id)
    return S.create_contract(actor, body.model_dump(exclude_none=True))


@app.get("/api/contracts/{cid}")
def get_contract(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    actor = _actor(x_account_id)
    return S.contract_detail(actor, cid)


@app.post("/api/contracts/{cid}/exit")
def exit_contract(cid: str, body: dict[str, Any] | None = None,
                  x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    actor = _actor(x_account_id)
    return S.exit_contract(actor, cid, body or {})


@app.get("/api/contracts/{cid}/timeline")
def timeline(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    actor = _actor(x_account_id)
    from .db import connect
    conn = connect()
    try:
        return {"timeline": S.timeline(conn, cid, actor)}
    finally:
        conn.close()


@app.get("/api/contracts/{cid}/readiness")
def readiness(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    actor = _actor(x_account_id)
    from .db import connect
    conn = connect()
    try:
        return {"readiness": S._readiness(conn, cid)}
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 条款 / 变量编辑
# --------------------------------------------------------------------------- #
@app.post("/api/contracts/{cid}/clauses")
def add_clause(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.add_clause(_actor(x_account_id), cid, body)


@app.patch("/api/contracts/{cid}/clauses/{clid}")
def update_clause(cid: str, clid: str, body: dict[str, Any],
                  x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.update_clause(_actor(x_account_id), cid, clid, body)


@app.delete("/api/contracts/{cid}/clauses/{clid}")
def delete_clause(cid: str, clid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.delete_clause(_actor(x_account_id), cid, clid)


@app.post("/api/contracts/{cid}/clauses/{clid}/move")
def move_clause(cid: str, clid: str, body: dict[str, Any],
                x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.move_clause(_actor(x_account_id), cid, clid, (body or {}).get("direction", "down"))


@app.post("/api/contracts/{cid}/clauses/reorder")
def reorder_clauses(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.reorder_clauses(_actor(x_account_id), cid, body.get("ordered_ids") or [])


@app.post("/api/contracts/{cid}/variables")
def upsert_variable(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.upsert_variable(_actor(x_account_id), cid, body)


@app.patch("/api/variables/{vid}")
def update_variable(vid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.update_variable(_actor(x_account_id), vid, body)


@app.delete("/api/variables/{vid}")
def delete_variable(vid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.delete_variable(_actor(x_account_id), vid)


@app.get("/api/contracts/{cid}/validation")
def validation(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.validation_report(_actor(x_account_id), cid)


@app.get("/api/contracts/{cid}/working-diff")
def working_diff(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.working_diff(_actor(x_account_id), cid)


@app.get("/api/contracts/{cid}/snapshots")
def snapshots(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return {"snapshots": S.list_snapshots(_actor(x_account_id), cid)}


@app.get("/api/snapshots/{sid}")
def snapshot(sid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.snapshot_detail(_actor(x_account_id), sid)


@app.get("/api/contracts/{cid}/compare/{left}/{right}")
def compare(cid: str, left: str, right: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.compare_versions(_actor(x_account_id), cid, left, right)


# --------------------------------------------------------------------------- #
# 内部审核与法务私域
# --------------------------------------------------------------------------- #
@app.post("/api/contracts/{cid}/review/submit")
def submit_review(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.submit_review(_actor(x_account_id), cid)


@app.post("/api/contracts/{cid}/notes")
def add_note(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.add_legal_note(_actor(x_account_id), cid, body)


@app.patch("/api/notes/{nid}")
def update_note(nid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.update_legal_note(_actor(x_account_id), nid, body)


@app.post("/api/reviews/{rid}/legal-decide")
def legal_decide(rid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.legal_decide(_actor(x_account_id), rid, body)


@app.post("/api/reviews/{rid}/approve")
def approve(rid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.approve_review(_actor(x_account_id), rid, body)


# --------------------------------------------------------------------------- #
# 文书交换：发包 / 收件 / 应用 / 回稿 / 拒绝 / 撤回 / 采纳 / 接受 / 定稿
# --------------------------------------------------------------------------- #
@app.post("/api/contracts/{cid}/packages")
def issue_package(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.issue_package(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/withdraw/{pid}")
def withdraw(cid: str, pid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.withdraw_package(_actor(x_account_id), cid, pid)


@app.get("/api/packages/{pid}")
def get_package(pid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.get_package_for_actor(_actor(x_account_id), pid)


@app.get("/api/packages/{pid}/download")
def download_package(pid: str, x_account_id: str | None = Header(default=None)) -> Response:
    actor = _actor(x_account_id)
    p, pkg = S.download_package(actor, pid)
    return Response(content=json.dumps(pkg, ensure_ascii=False, indent=2),
                    media_type="application/json; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{pkg.get("format","package")}-{pid}.json"'})


@app.post("/api/packages/{pid}/apply")
def apply_package(pid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.apply_package(_actor(x_account_id), pid)


@app.post("/api/contracts/{cid}/inbox/clear-baseline")
def clear_baseline(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.clear_counter_baseline(_actor(x_account_id), cid)


@app.post("/api/contracts/{cid}/baseline-request")
def baseline_request(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.request_supplement(_actor(x_account_id), cid)


@app.post("/api/contracts/{cid}/counter-reply")
def counter_reply(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.create_counter_reply(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/full-reply")
def full_reply(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.create_full_reply_document(_actor(x_account_id), cid, body.get("document") or {},
                                        body.get("note", ""), body.get("ancestor_snapshot_id"))


@app.post("/api/packages/{pid}/reject")
def reject_package(pid: str, body: dict[str, Any] | None = None,
                   x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.reject_package(_actor(x_account_id), pid, body or {})


@app.post("/api/packages/{pid}/adopt")
def adopt_reply(pid: str, body: dict[str, Any] | None = None,
                x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.adopt_reply(_actor(x_account_id), pid, body or {})


@app.post("/api/contracts/{cid}/accept")
def accept(cid: str, body: dict[str, Any] | None = None,
           x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.accept_draft(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/finalize")
def finalize(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return S.finalize_contract(_actor(x_account_id), cid)


@app.get("/api/contracts/{cid}/acceptances")
def acceptances(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return {"acceptances": S.list_acceptances(_actor(x_account_id), cid)}


# --------------------------------------------------------------------------- #
# 续约 / 不续约通知办理
# --------------------------------------------------------------------------- #
@app.get("/api/renewal/calendars")
def renewal_calendars() -> dict[str, Any]:
    return {"calendars": {k: {"name": v["name"], "short": v["short"],
                               "covered_months": v["covered_months"],
                               "fictional_off_days": v["fictional_off_days"]}
                          for k, v in R.CALENDARS.items()},
            "strategies": R.STRATEGY_LABEL}


@app.get("/api/renewal/calendar/{calendar}/month/{year}/{month}")
def renewal_calendar_month(calendar: str, year: int, month: int) -> dict[str, Any]:
    """预览某对方日历某月的对方工作日（工作日场景 / 预览页使用）。"""
    days = R.month_workdays(calendar, year, month)
    return {"calendar": calendar, "year": year, "month": month,
            "workdays": [{"day": i, "date": d.isoformat(),
                          "weekday": "一二三四五六日"[d.weekday()]} for i, d in enumerate(days, start=1)]}


class RenewalPreviewBody(BaseModel):
    calendar: str = "hongji"
    expiry_date: str
    window_start_day: int = 10
    window_end_day: int = 20
    send_strategy: str = "early"


@app.post("/api/renewal/preview")
def renewal_preview(body: RenewalPreviewBody, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    _actor(x_account_id)
    return {"plan": R.window_preview(body.calendar, body.expiry_date, body.window_start_day,
                                     body.window_end_day, body.send_strategy)}


@app.get("/api/contracts/{cid}/renewal")
def renewal_get(cid: str, x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.renewal_overview(_actor(x_account_id), cid)


@app.post("/api/contracts/{cid}/renewal/terms")
def renewal_terms(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.upsert_terms(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/decision")
def renewal_decision(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.business_decide(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/approve")
def renewal_approve(cid: str, body: dict[str, Any] | None = None,
                    x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.approve_decision(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/cancel-before-send")
def renewal_cancel(cid: str, body: dict[str, Any] | None = None,
                   x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.cancel_before_send(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/run-executor")
def renewal_run_executor(cid: str, body: dict[str, Any] | None = None,
                         x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.run_executor(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/receiver-tick")
def renewal_receiver_tick(cid: str, body: dict[str, Any] | None = None,
                          x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.receiver_tick(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/query-status")
def renewal_query_status(cid: str, body: dict[str, Any] | None = None,
                         x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.query_notice_status(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/resend")
def renewal_resend(cid: str, body: dict[str, Any] | None = None,
                   x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.resend_notice(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/request-restoration")
def renewal_request_restoration(cid: str, body: dict[str, Any] | None = None,
                                x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.request_restoration(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/restoration/{rid}/respond")
def renewal_respond_restoration(cid: str, rid: str, body: dict[str, Any],
                                x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.respond_restoration(_actor(x_account_id), cid, rid, body or {})


@app.post("/api/contracts/{cid}/renewal/adjudicate")
def renewal_adjudicate(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.adjudicate(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/correct")
def renewal_correct(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.correct_terms(_actor(x_account_id), cid, body or {})


@app.post("/api/contracts/{cid}/renewal/receiver-script")
def renewal_receiver_script(cid: str, body: dict[str, Any], x_account_id: str | None = Header(default=None)) -> dict[str, Any]:
    return R.set_receiver_script(_actor(x_account_id), cid, body or {})


# --------------------------------------------------------------------------- #
# 演示与自检
# --------------------------------------------------------------------------- #
@app.post("/api/demo/reset")
def demo_reset() -> dict[str, Any]:
    return S.reset_demo_data()


@app.post("/api/demo/verify")
def demo_verify() -> dict[str, Any]:
    return run_verification(reset=True)


@app.post("/api/demo/scenario/{name}")
def demo_scenario(name: str) -> dict[str, Any]:
    return run_one(name)


# --------------------------------------------------------------------------- #
# 前端静态托管（构建产物存在时）+ SPA 回退
# --------------------------------------------------------------------------- #
DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
if DIST_DIR.exists():
    assets_dir = DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str) -> Response:
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"ok": False, "error": {"code": "NOT_FOUND",
                                                                                  "message": f"API 路径不存在：/{full_path}"}})
        candidate = DIST_DIR / full_path
        if full_path and candidate.is_file() and DIST_DIR in candidate.resolve().parents:
            return FileResponse(str(candidate))
        index = DIST_DIR / "index.html"
        if index.exists():
            return FileResponse(str(index))
        return JSONResponse(status_code=404, content={"ok": False, "error": {"code": "NO_FRONTEND",
                                                                                 "message": "frontend/dist 尚未构建"}})
else:
    @app.get("/", include_in_schema=False)
    def root_placeholder() -> dict[str, Any]:
        return {"ok": True, "message": "后端运行中；前端开发模式请启动 frontend（npm run dev），"
                                       "或先执行 npm run build 由本服务托管 dist。",
                "docs": "/docs"}
