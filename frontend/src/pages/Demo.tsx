import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { toast } from '../components/Toast'
import { Badge, Button, Spinner } from '../components/ui'
import type { ScenarioEntry, VerifyReport } from '../types'

const SCENARIO_META: { key: string; title: string; desc: string; contractPath?: string; renewal?: boolean }[] = [
  { key: 'scale_paths', title: '百条规模 · 双路字数 · 真实包回读', desc: '100 条每条 100 字；整稿初稿 10000 + 五轮各 10000 = 60000；增量初稿 10000 + 五轮改文 1000 = 11000；清基线后补 10000 整稿。' },
  { key: 'story_definition_swap', title: '演示1 偷换交付日定义', desc: '对方只改违约期限 15→30，同包偷换 delivery_date 2027-06-30→2027-09-30 与定义条款；同屏显示内容差异、变量使用位置与 cl_breach/cl_accept→cl_def 受影响引用；多操作原子性反例。' },
  { key: 'delete_definition', title: '演示2 删除被引用定义', desc: '删除 cl_def 后立即报 ≥2 处 E_DANGLING_REF，发送被 INTEGRITY_BLOCKED；改写引用解决后重新审核批准才发送成功，回读无悬空。' },
  { key: 'insert_old_position', title: '演示3 插条后旧位置回稿', desc: '中间插入新条导致序号重排与引用标签变化；对方基于插条前旧整稿改“旧第4条”（稳定 id ip_c4，现第5条）；稳定身份三方合并保留插条且改动落对条款。' },
  { key: 'concurrent_issuance', title: '演示4 两人同时出正式版本', desc: '经办与批准人两个会话持同一代次并发发送；BEGIN IMMEDIATE + work_revision 乐观锁保证恰好一个成功、另一个 409 WORK_REVISION_CONFLICT，只产生一份发包事实。' },
  { key: 'leak_check', title: '演示5 内部备注泄露尝试', desc: '写入含 LEAK-MARKER 的法务私域备注；以对方账号扫描合同详情、列表、全部包载荷、原始包行、快照行与时间线，零命中；越权写法务/改条款/批准均 403。' },
  { key: 'accept_then_change', title: '演示6 同稿接受→一方再改→重置→还原→再定稿', desc: '双方接受同一 H1 进入待定稿；下载不产生接受；旧接受可还原 15 日旧稿；对方改变量后状态退回协商、旧接受被取代但事实保留；重新收敛后定稿并绑定新接受。' },
  { key: 'withdraw_exit', title: '补充 撤回与退出', desc: '未齐接受可撤回提案，已发送事实与对方回应保留，已撤回包不能被应用；任一方可退出，合同 terminated 后写操作被冻结。' },
  { key: 'renewal_early', title: '续约·早发（第10日发/第11日送达）', renewal: true, desc: '窗口第10–20个对方工作日、末日包含；早发第10日发出、第11日正常送达满足不续；第17日改主意须请求对方同意撤销，未同意前已送达效力保留。' },
  { key: 'renewal_late', title: '续约·晚发（第18日发/第19日送达）', renewal: true, desc: '晚发留到距末日还余2个对方工作日的第18日执行点；第17日业务决定继续合作可停止尚未发出的动作（发件前撤销批准）。' },
  { key: 'renewal_late_refuse_remedy', title: '续约·末日拒收后第20日补办', renewal: true, desc: '晚发首次第19日被明确拒收，须在第20日（末日包含）内对原通知号补获合格送达；否则无送达证据、列可能自动续约，不得把接口已接受当送达。' },
  { key: 'renewal_outside_window', title: '续约·窗口外提前发送被拒', renewal: true, desc: '第9日（窗口前）执行器拒绝提前发送；到期日早于窗口末日不自洽被拒；日历未覆盖月份拒绝猜节假日；改正到窗口内即正常送达。' },
  { key: 'renewal_other_calendar', title: '续约·不同对方日历', renewal: true, desc: '同一到期日、宏基历与明江历固定虚构工作日表不同，第10/第18个对方工作日随之平移；按明江历在其计划点发出、下一明江工作日送达合格。' },
  { key: 'renewal_unknown_deadline', title: '续约·未知回执跨末日', renewal: true, desc: '第19日发出、收件端回执“未知”不等于送达；未知不能换号轰炸，先按原通知号查；跨末日后列可能自动续约/仍待核，不认定有效不续。' },
  { key: 'renewal_cancel_restore', title: '续约·批准撤回与发件同刻/送达后恢复', renewal: true, desc: '发件前撤销批准零外部动作；发件动作已产生后同刻撤回被拒；有效送达后申请恢复须对方另行同意，合意恢复后不得再认定有效不续。' },
  { key: 'renewal_correction', title: '续约·送达判据/日历更正', renewal: true, desc: '更正送达判据只影响尚未结定的通知并提示已发风险；历史送达证明保原判据内容，结果认定与更正解耦、仍可依历史证据认定。' },
]

export default function DemoPage() {
  const nav = useNavigate()
  const [report, setReport] = useState<VerifyReport | null>(null)
  const [running, setRunning] = useState(false)
  const [single, setSingle] = useState<Record<string, any>>({})
  const [runningKey, setRunningKey] = useState<string | null>(null)
  const [openKeys, setOpenKeys] = useState<Record<string, boolean>>({})

  async function runAll() {
    setRunning(true); setReport(null)
    try {
      const r = await api.demoVerify() as VerifyReport
      setReport(r)
      toast(`自检完成：${r.passed_checks}/${r.total_checks} 项通过`, r.ok ? 'success' : 'error', 6000)
    } catch (e: any) { toast(e.message, 'error') } finally { setRunning(false) }
  }

  async function runOne(key: string) {
    setRunningKey(key)
    try {
      const r = await api.demoScenario(key)
      setSingle((m) => ({ ...m, [key]: r }))
      setOpenKeys((m) => ({ ...m, [key]: true }))
      toast(`${key}：${r.ok ? '全部检查通过' : '存在失败'}`, r.ok ? 'success' : 'error', 6000)
    } catch (e: any) { toast(e.message, 'error') } finally { setRunningKey(null) }
  }

  const scenarioByKey = new Map((report?.scenarios ?? []).map((s) => [s.key, s]))
  const metrics = report?.metrics

  return (
    <div className="main" style={{ maxWidth: 1280 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">演示剧场与协议自检</h1>
          <div className="page-subtitle">
            所有场景都由后端真实执行（真实生成协议包、回读重建、落 SQLite 事实、并发线程与 HTTP 外部视角）。
            「运行全部自检」会重置并重建全部演示合同（不影响你手工创建的合同与种子示范合同）。
          </div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={() => nav('/')}>返回工作台</Button>
          <Button onClick={runAll} disabled={running}>{running ? '正在执行 111 项检查…' : '🚀 运行全部自检（111 项）'}</Button>
        </div>
      </div>

      {running && <div className="card card-pad"><Spinner label="正在运行双路规模计量与十七个场景（约数秒）…" /></div>}

      {report && (
        <>
          <div className={cnBanner(report.ok)} style={{ marginBottom: 16 }}>
            <div style={{ fontSize: 22 }}>{report.ok ? '✅' : '❌'}</div>
            <div>
              <b style={{ fontSize: 16 }}>总体结果：{report.ok ? 'ALL CHECKS PASSED' : '存在失败项'}</b>
              <div className="muted" style={{ fontSize: 12.5 }}>{report.passed_checks}/{report.total_checks} 项检查通过 · {report.started_at} → {report.finished_at}</div>
            </div>
          </div>

          {metrics && (
            <div className="stat-cards" style={{ gridTemplateColumns: 'repeat(4,1fr)' }}>
              <Metric value="60000" label="整稿路径累计正文字数（初稿10000+五轮×10000）" ok={metrics.full_path?.total_document_text_chars === 60000} />
              <Metric value="11000" label="增量路径内容字数（初稿10000+五轮改文1000）" ok={metrics.delta_path?.total_content_text_chars === 11000} />
              <Metric value="1000" label="五轮变更包实际携带改文字数（5×2×100）" ok={metrics.delta_path?.changed_text_total === 1000} />
              <Metric value="10000" label="基线清除后补送完整稿字数（回读通过）" ok={metrics.baseline_recovery?.supplement_full_chars === 10000 && metrics.baseline_recovery?.delta_after_supplement_ok} />
            </div>
          )}

          <div className="card card-pad" style={{ marginBottom: 16 }}>
            <div className="card-title">自检场景结果（点击展开每项检查与明细）</div>
            {report.scenarios.map((s) => (
              <ScenarioBlock key={s.key} s={s} open={!!openKeys[s.key]} onToggle={() => setOpenKeys((m) => ({ ...m, [s.key]: !m[s.key] }))}
                onOpenContract={(cid) => nav(`/contract/${cid}/${SCENARIO_META.find((x) => x.key === s.key)?.renewal ? 'renewal' : 'inbox'}`)} />
            ))}
          </div>
        </>
      )}

      <div className="card card-pad">
        <div className="card-title">按题目六个演示点逐个执行（会重建该场景合同）</div>
        <div className="grid gap-12">
          {SCENARIO_META.map((m) => {
            const s: ScenarioEntry | undefined = scenarioByKey.get(m.key) || single[m.key]
            const isRunning = runningKey === m.key
            return (
              <div key={m.key} className="scenario-card" style={{ marginBottom: 0 }}>
                <div className="scenario-head" style={{ cursor: 'default' }}>
                  <span style={{ fontSize: 18 }}>{m.key === 'scale_paths' ? '📏' : '🎬'}</span>
                  <div style={{ flex: 1 }}>
                    <div className="scenario-title">{m.title}</div>
                    <div className="muted" style={{ fontSize: 12, fontWeight: 400, marginTop: 2 }}>{m.desc}</div>
                  </div>
                  {s && <Badge tone={s.ok ? 'green' : 'red'}>{s.ok ? `${s.checks.filter((c) => c.ok).length}/${s.checks.length} 通过` : '失败'}</Badge>}
                  <Button size="sm" variant="secondary" onClick={() => runOne(m.key)} disabled={isRunning}>{isRunning ? '执行中…' : '执行此场景'}</Button>
                </div>
                {s && (openKeys[m.key] || !!single[m.key]) && (
                  <div>
                    {s.error && <div className="check-row"><span className="check-icon check-fail">!</span><div><b>场景异常：{s.error.type}: {s.error.message}</b><div className="check-detail">{s.error.trace?.slice(-800)}</div></div></div>}
                    {s.checks.map((c, i) => (
                      <div key={i} className="check-row">
                        <span className={cnCheck(c.ok)}>{c.ok ? '✓' : '×'}</span>
                        <div style={{ flex: 1 }}>
                          <div>{c.name}</div>
                          {!c.ok && c.detail !== '' && <div className="check-detail">{safeJson(c.detail)}</div>}
                          {c.ok && c.detail && typeof c.detail === 'object' && <details><summary className="check-detail" style={{ cursor: 'pointer' }}>查看明细</summary><div className="check-detail">{safeJson(c.detail)}</div></details>}
                        </div>
                      </div>
                    ))}
                    {s.result?.contract_id && (
                      <div className="check-row">
                        <span className="check-icon check-ok">→</span>
                        <div><Button size="sm" variant="primary" onClick={() => nav(`/contract/${s.result.contract_id}/${m.renewal ? 'renewal' : 'inbox'}`)}>{m.renewal ? '打开续约办理' : '打开该演示合同（对方收件端）'}</Button>
                          {m.renewal
                            ? <>{' '}<Button size="sm" variant="secondary" onClick={() => nav(`/contract/${s.result.contract_id}/renewal?tab=outcome`)}>结果认定</Button></>
                            : <>{' '}<Button size="sm" variant="secondary" onClick={() => nav(`/contract/${s.result.contract_id}/edit`)}>编辑页</Button>
                              {' '}<Button size="sm" variant="secondary" onClick={() => nav(`/contract/${s.result.contract_id}/final`)}>定稿/还原</Button></>}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      </div>

      <div className="card card-pad mt-16">
        <div className="card-title">命令行验证</div>
        <p style={{ fontSize: 13, lineHeight: 1.9, color: 'var(--ink-2)' }}>
          后端进程内电池：<code className="mono">cd backend &amp;&amp; .venv/bin/python -m app.verifier</code>（当前应为 111/111）<br />
          HTTP 端到端（含真实外部视角泄露扫描与续约全流程）：先启动 <code className="mono">.venv/bin/uvicorn app.main:app --port 8000</code>，再运行
          <code className="mono"> python scripts/verify_http.py</code>（当前 51/51）。<br />
          Docker 一键：<code className="mono">docker compose up --build</code>，访问 http://localhost:8000 。
        </p>
      </div>
    </div>
  )
}

function cnBanner(ok: boolean) {
  return `readiness-banner ${ok ? 'readiness-ready' : 'readiness-pending'}`
}
function cnCheck(ok: boolean) {
  return `check-icon ${ok ? 'check-ok' : 'check-fail'}`
}
function safeJson(x: any): string {
  try { return JSON.stringify(x, null, 1).slice(0, 2200) } catch { return String(x) }
}

function Metric({ value, label, ok }: { value: string; label: string; ok: boolean }) {
  return (
    <div className="stat-card metric-card" style={{ borderColor: ok ? '#bbf7d0' : '#f0c4c4' }}>
      <div className="metric-value" style={{ color: ok ? 'var(--green)' : 'var(--red)' }}>{value}</div>
      <div className="metric-label">{label}</div>
      <div style={{ marginTop: 6 }}><Badge tone={ok ? 'green' : 'red'}>{ok ? '核验一致' : '不一致'}</Badge></div>
    </div>
  )
}

function ScenarioBlock({ s, open, onToggle, onOpenContract }: { s: ScenarioEntry; open: boolean; onToggle: () => void; onOpenContract: (cid: string) => void }) {
  const meta = SCENARIO_META.find((m) => m.key === s.key)
  const cid = s.result?.contract_id as string | undefined
  return (
    <div className="scenario-card">
      <button className="scenario-head" onClick={onToggle}>
        <span className={cnCheck(s.ok)} style={{ position: 'static', width: 22, height: 22 }}>{s.ok ? '✓' : '×'}</span>
        <span className="scenario-title">{meta?.title || s.title}</span>
        <Badge tone={s.ok ? 'green' : 'red'}>{s.checks.filter((c) => c.ok).length}/{s.checks.length}</Badge>
        <span style={{ color: 'var(--ink-3)' }}>{open ? '▲' : '▼'}</span>
      </button>
      {open && (
        <div>
          {s.error && <div className="check-row"><span className="check-icon check-fail">!</span><div><b>场景异常：{s.error.type}: {s.error.message}</b><div className="check-detail">{s.error.trace?.slice(-1200)}</div></div></div>}
          {s.checks.map((c, i) => (
            <div key={i} className="check-row">
              <span className={cnCheck(c.ok)}>{c.ok ? '✓' : '×'}</span>
              <div style={{ flex: 1 }}>
                <div>{c.name}</div>
                {!c.ok && <div className="check-detail">{safeJson(c.detail)}</div>}
                {c.ok && c.detail && typeof c.detail === 'object' && (
                  <details><summary className="check-detail" style={{ cursor: 'pointer' }}>明细</summary><div className="check-detail">{safeJson(c.detail)}</div></details>
                )}
              </div>
            </div>
          ))}
          {cid && <div className="check-row"><span className="check-icon check-ok">→</span>
            <div><Button size="sm" variant="primary" onClick={() => onOpenContract(cid)}>{meta?.renewal ? '打开续约办理 →' : '打开演示合同收件端 →'}</Button></div>
          </div>}
        </div>
      )}
    </div>
  )
}
