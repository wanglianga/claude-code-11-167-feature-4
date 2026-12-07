#!/usr/bin/env python3
"""HTTP 端到端验证：对正在运行的 FastAPI 服务执行登录/鉴权/自检电池/泄露扫描。

用法：
    # 先启动后端：cd backend && .venv/bin/uvicorn app.main:app --port 8000
    python scripts/verify_http.py [base_url]

仅使用标准库；退出码 0 表示全部通过。
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
MARKER = "LEAK-MARKER-9F3K2-XYZ-内部秘密"
failures: list[str] = []
passes = 0


def call(method: str, path: str, account: str | None = None, body: dict | None = None,
         raw: bool = False):
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if account:
        headers["X-Account-Id"] = account
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            text = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8")
        status = e.code
    if raw:
        return status, text
    try:
        return status, json.loads(text)
    except json.JSONDecodeError:
        return status, {"_raw": text[:500]}


def check(name: str, ok: bool, detail: str = "") -> None:
    global passes
    if ok:
        passes += 1
        print(f"  [PASS] {name} {detail}")
    else:
        failures.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    print(f"== HTTP 验证目标：{BASE} ==")
    status, health = call("GET", "/api/health")
    check("健康检查 200", status == 200 and health.get("ok") is True, str(health)[:120])

    status, _ = call("GET", "/api/contracts")
    check("无 X-Account-Id 访问受保护接口返回 401", status == 401, f"status={status}")

    for username in ("officer", "legal", "approver", "counterparty"):
        st, r = call("POST", "/api/auth/login", body={"username": username, "password": "demo1234"})
        check(f"登录 {username}/demo1234", st == 200 and r.get("account", {}).get("role"),
              f"status={st} role={r.get('account', {}).get('role')}")
    st, r = call("POST", "/api/auth/login", body={"username": "officer", "password": "wrong"})
    check("错误密码登录被拒 401", st == 401 and r.get("error", {}).get("code") == "LOGIN_FAILED",
          f"status={st}")

    print("\n== 运行服务端完整自检电池（/api/demo/verify） ==")
    st, rep = call("POST", "/api/demo/verify", body={})
    check("自检接口 200", st == 200, f"status={st}")
    if st == 200:
        check("自检电池 overall_ok=true", rep.get("ok") is True,
              f"{rep.get('passed_checks')}/{rep.get('total_checks')} checks")
        for s in rep.get("scenarios", []):
            check(f"场景 {s['key']}", s.get("ok") is True,
                  f"{sum(1 for c in s['checks'] if c['ok'])}/{len(s['checks'])}"
                  + (f" ERROR={s['error']['message']}" if s.get("error") else ""))
        m = rep.get("metrics", {})
        fp, dp = m.get("full_path", {}), m.get("delta_path", {})
        check("整稿两路计量 60000 字", fp.get("total_document_text_chars") == 60000,
              str(fp.get("total_document_text_chars")))
        check("增量计量 11000 字（改文 1000）",
              dp.get("total_content_text_chars") == 11000 and dp.get("changed_text_total") == 1000,
              str({k: dp.get(k) for k in ("initial_chars", "changed_text_total", "total_content_text_chars")}))

    print("\n== 真实 HTTP 外部视角泄露扫描（对方账号） ==")
    st, lst = call("GET", "/api/contracts", account="acc_counter")
    leak_c = next((c for c in lst.get("contracts", []) if c.get("demo_tag") == "leak_check"), None)
    check("找到泄露演示合同", leak_c is not None, str(leak_c and leak_c["id"]))
    if leak_c:
        cid = leak_c["id"]
        st, detail = call("GET", f"/api/contracts/{cid}", account="acc_counter")
        blob = json.dumps(detail, ensure_ascii=False)
        check("对方合同详情无内部泄露标记", MARKER not in blob and "真实底线是违约金" not in blob,
              f"status={st} bytes={len(blob)}")
        for p in detail.get("packages", []):
            st, pkg = call("GET", f"/api/packages/{p['id']}", account="acc_counter")
            b = json.dumps(pkg, ensure_ascii=False)
            check(f"对方读取包 {p['format']} {p['id'][:12]} 无备注泄露",
                  MARKER not in b and "法务私域" not in b, f"status={st}")
        st, r = call("POST", f"/api/contracts/{cid}/notes", account="acc_counter",
                     body={"content": "counter attempt"})
        check("对方尝试写法务备注被 403", st == 403 and r.get("error", {}).get("code") == "FORBIDDEN_ROLE",
              f"status={st}")
        st, r = call("PATCH", f"/api/contracts/{cid}/clauses/cl_breach", account="acc_counter",
                     body={"text": "hack"})
        check("对方尝试改条款被 403", st == 403, f"status={st}")
        st, raw = call("GET", f"/api/packages/{detail['packages'][0]['id']}/download",
                       account="acc_counter", raw=True)
        check("对方下载原始包为 200 且无泄露", st == 200 and MARKER not in raw, f"status={st}")

    print("\n== 续约 / 不续约通知办理（HTTP 全流程） ==")
    st, cals = call("GET", "/api/renewal/calendars")
    check("续约日历字典接口 200 且含两套固定虚构日历", st == 200 and len(cals.get("calendars", {})) >= 2, f"status={st}")
    st, prev = call("POST", "/api/renewal/preview", account="acc_officer",
                    body={"calendar": "hongji", "expiry_date": "2026-12-31", "send_strategy": "early"})
    plan = (prev or {}).get("plan", {})
    check("早发窗口核算：末日=第20个对方工作日(2026-12-30)、计划发件=第10个对方工作日(2026-12-15)",
          st == 200 and plan.get("window_end") == "2026-12-30" and plan.get("planned_send_date") == "2026-12-15",
          f"status={st} plan={plan.get('planned_send_date')}/{plan.get('window_end')}")
    st, prevl = call("POST", "/api/renewal/preview", account="acc_officer",
                     body={"calendar": "hongji", "expiry_date": "2026-12-31", "send_strategy": "late"})
    planl = (prevl or {}).get("plan", {})
    check("晚发窗口核算：计划发件=距末日还余2个对方工作日的第18日(2026-12-28)",
          st == 200 and planl.get("planned_send_date") == "2026-12-28", f"plan={planl.get('planned_send_date')}")
    st, prevu = call("POST", "/api/renewal/preview", account="acc_officer",
                     body={"calendar": "hongji", "expiry_date": "2027-03-31", "send_strategy": "early"})
    check("日历未覆盖月份拒绝猜节假日（E_CALENDAR_NOT_COVERED/422）",
          st == 422 and prevu.get("error", {}).get("code") == "E_CALENDAR_NOT_COVERED", f"status={st}")

    # 新建独立合同跑一遍（避免反复验证时改动种子合同状态）：期限 -> 决定 -> 批准 -> 发件 -> 回执 -> 认定
    st, cd = call("POST", "/api/contracts", account="acc_officer",
                  body={"template": "story", "title": "HTTP续约验证合同", "demo_tag": "verify_http_renewal"})
    rcid = (cd or {}).get("contract", {}).get("id")
    check("为 HTTP 续约验证新建合同", st == 200 and rcid, f"status={st}")
    if rcid:
        st, _tm = call("POST", f"/api/contracts/{rcid}/renewal/terms", account="acc_officer",
                       body={"calendar": "hongji", "expiry_date": "2026-12-31", "window_start_day": 10,
                             "window_end_day": 20, "send_strategy": "early"})
        check("录入双方确认的到期日与工作日窗（早发）", st == 200, f"status={st}")
        st, rv = call("GET", f"/api/contracts/{rcid}/renewal", account="acc_officer")
        check("续约总览：计划发件=第10个对方工作日 2026-12-15，末日 2026-12-30",
              st == 200 and rv.get("plan", {}).get("planned_send_date") == "2026-12-15"
              and rv.get("plan", {}).get("window_end") == "2026-12-30", f"status={st}")
        st, _d = call("POST", f"/api/contracts/{rcid}/renewal/decision", account="acc_approver",
                      body={"intent": "non_renew", "decided_on": "2026-12-15"})
        check("业务负责人可作出不续约决定", st == 200, f"status={st}")
        st, _t = call("POST", f"/api/contracts/{rcid}/renewal/decision", account="acc_counter",
                      body={"intent": "non_renew"})
        check("对方账号不能作出业务决定（403）", st == 403 and _t.get("error", {}).get("code") == "FORBIDDEN_ROLE",
              f"status={st}")
        st, early = call("POST", f"/api/contracts/{rcid}/renewal/run-executor", account="acc_officer",
                         body={"on_date": "2026-12-15"})
        check("未获管理员批准时执行器不发送（无待发通知，NO_NOTICE）",
              st == 409 and early.get("error", {}).get("code") == "NO_NOTICE",
              f"status={st} code={early.get('error', {}).get('code')}")
        st, _a = call("POST", f"/api/contracts/{rcid}/renewal/approve", account="acc_officer", body={})
        n = (_a or {}).get("notice") or {}
        check("管理员核依据批准后生成待发通知（approved_pending_send）",
              st == 200 and n.get("status") == "approved_pending_send", f"status={st} notice={n.get('status')}")
        st, _r = call("POST", f"/api/contracts/{rcid}/renewal/run-executor", account="acc_officer",
                      body={"on_date": "2026-12-15"})
        check("早发：第10日实际发出（发出≠送达）",
              st == 200 and _r.get("executor", {}).get("action") == "sent", f"status={st} act={_r.get('executor')}")
        st, _c = call("POST", f"/api/contracts/{rcid}/renewal/receiver-tick", account="acc_counter",
                      body={"on_date": "2026-12-16"})
        n2 = (_c or {}).get("overview", {}).get("notice", {})
        check("早发：第11个对方工作日 2026-12-16 真实送达且合格",
              st == 200 and n2.get("status") == "delivered" and n2.get("valid_delivery_attempt")
              and n2.get("attempts", [{}])[-1].get("result_on") == "2026-12-16",
              f"status={st} notice={n2.get('status')}")
        st, _q = call("POST", f"/api/contracts/{rcid}/renewal/query-status", account="acc_officer", body={})
        check("可按原通知号查询原结果", st == 200 and _q.get("notice_no") == n2.get("notice_no"), f"status={st}")
        st, _o = call("POST", f"/api/contracts/{rcid}/renewal/adjudicate", account="acc_officer",
                      body={"outcome": "effective_non_renew"})
        check("合约管理员认定有效不续并给出下一步", st == 200 and _o.get("outcome", {}).get("outcome") == "effective_non_renew",
              f"status={st}")
        st, _x = call("POST", f"/api/contracts/{rcid}/renewal/adjudicate", account="acc_counter",
                      body={"outcome": "effective_non_renew"})
        check("对方账号不能认定合同结果（403）", st == 403, f"status={st}")

    print("\n== 前端托管检查（若已构建） ==")
    st, html = call("GET", "/", raw=True)
    if st == 200 and "<div id=\"root\"" in html:
        check("FastAPI 托管 frontend/dist index.html", True, f"bytes={len(html)}")
    else:
        print(f"  [INFO] 前端 dist 尚未构建或未托管（status={st}）；开发模式可用 Vite 5173")

    print(f"\n== 结果：{passes} 通过，{len(failures)} 失败 ==")
    if failures:
        for f in failures:
            print("  -", f)
        return 1
    print("HTTP_VERIFY_ALL_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
