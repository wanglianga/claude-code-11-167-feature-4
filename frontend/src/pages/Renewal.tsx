import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { toast } from '../components/Toast'
import { Badge, Button, ConfirmDialog, ErrorBox, Field, Modal, Spinner } from '../components/ui'
import { cn, fmtTime } from '../protocol'
import type { RenewalOverview, RenewalPlan } from '../types'

const INTENT_LABEL: Record<string, string> = { renew: '续约', non_renew: '不续约' }
const DECISION_LABEL: Record<string, string> = {
  proposed: '待管理员核依据', approved: '已批准', cancelled: '已撤销',
  restored_by_agreement: '双方同意恢复',
}
const NOTICE_LABEL: Record<string, string> = {
  approved_pending_send: '已批准·待发出', sent_waiting: '已发出·待送达',
  delivered: '已有效送达', refused: '被拒收', unknown: '未知回执',
  expired_no_proof: '窗口错过·无证据', cancelled_before_send: '发件前已撤销',
  restored: '双方同意恢复',
}
const OUTCOME_LABEL: Record<string, string> = {
  effective_non_renew: '有效不续', auto_renewed: '已续约', pending_review: '仍待核',
}

type TabKey = 'terms' | 'window' | 'notice' | 'outcome'
const TABS: { key: TabKey; label: string }[] = [
  { key: 'terms', label: '① 合同期限与约定' },
  { key: 'window', label: '② 工作日窗预览' },
  { key: 'notice', label: '③ 业务批准 · 通知与送达' },
  { key: 'outcome', label: '④ 结果认定与边界' },
]

export default function Renewal() {
  const { cid = '' } = useParams()
  const nav = useNavigate()
  const { account } = useAuth()
  const [search] = useSearchParams()
  const [ov, setOv] = useState<RenewalOverview | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [tab, setTab] = useState<TabKey>((search.get('tab') as TabKey) || 'terms')
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(async () => {
    try { setOv(await api.getRenewal(cid) as RenewalOverview); setErr(null) } catch (e: any) { setErr(e.message) }
  }, [cid])
  useEffect(() => { void load() }, [load])

  const role = account?.role ?? ''
  const isCounter = role === 'counterparty'

  async function act(key: string, fn: () => Promise<any>, okMsg: string) {
    setBusy(key)
    try { await fn(); toast(okMsg, 'success'); await load() }
    catch (e: any) { toast(e.message, 'error', 7000) } finally { setBusy(null) }
  }

  if (err) return <div className="main"><ErrorBox error={{ message: err }} onRetry={load} /></div>
  if (!ov) return <div className="main"><Spinner label="加载续约办理…" /></div>

  const plan = ov.plan
  const notice = ov.notice
  const decision = ov.decision
  const outcome = ov.outcome
  const pendingRestoration = ov.restoration_requests.find((r) => r.status === 'pending')
  const latestRestoration = ov.restoration_requests[0]

  return (
    <div className="main" style={{ maxWidth: 1440 }}>
      <div className="page-header">
        <div>
          <div className="flex gap-8 center wrap">
            <h1 className="page-title" style={{ margin: 0 }}>到期续约 · 不续约通知办理</h1>
            <Badge tone="purple">{ov.contract.code}</Badge>
          </div>
          <div className="page-subtitle">
            {ov.contract.title} — 合同写了到期自动续约，建一条“不续约待办”并不能阻止续约；
            必须在约定通知窗内取得合格的通知送达证据。平台只执行已批准动作，不替企业作商业选择。
          </div>
        </div>
        <div className="page-actions">
          <Button variant="secondary" onClick={() => nav(`/contract/${cid}/edit`)}>{isCounter ? '收件箱' : '条款编辑'}</Button>
          {!isCounter && <Button variant="secondary" onClick={() => nav(`/contract/${cid}/inbox`)}>回稿收件</Button>}
          <Button variant="secondary" onClick={load} disabled={busy === 'reload'}>刷新</Button>
        </div>
      </div>

      <div className="renewal-boundary">{ov.boundary_notice}</div>

      {!isCounter && (
        <div className="renewal-statusbar">
          <StatusChip label="合同期限" value={ov.terms ? `到期 ${ov.terms.expiry_date} · ${ov.calendars[ov.terms.calendar]?.short}` : '未录入'} tone={ov.terms ? 'blue' : 'amber'} />
          <StatusChip label="业务决定" value={decision ? `${INTENT_LABEL[decision.intent]} · ${DECISION_LABEL[decision.status] || decision.status}` : '未决定'}
            tone={!decision ? 'gray' : decision.intent === 'non_renew' ? 'red' : 'green'} />
          <StatusChip label="通知" value={notice ? `#${notice.notice_no} · ${NOTICE_LABEL[notice.status] || notice.status}` : '—'}
            tone={notice?.status === 'delivered' ? 'green' : notice?.status === 'approved_pending_send' ? 'amber' : notice ? 'blue' : 'gray'} />
          <StatusChip label="结果认定" value={outcome ? OUTCOME_LABEL[outcome.outcome] || outcome.outcome : '待认定'}
            tone={outcome?.outcome === 'effective_non_renew' ? 'green' : outcome?.outcome === 'pending_review' ? 'amber' : outcome ? 'gray' : 'gray'} />
        </div>
      )}

      {isCounter ? (
        <CounterPanel ov={ov} cid={cid} load={load} pendingRestoration={pendingRestoration} />
      ) : (
        <>
          <div className="tabs">
            {TABS.map((t) => (
              <button key={t.key} className={cn('tab', tab === t.key && 'tab-active')} onClick={() => setTab(t.key)}>{t.label}</button>
            ))}
          </div>
          {tab === 'terms' && <TermsTab ov={ov} cid={cid} role={role} busy={busy} act={act} />}
          {tab === 'window' && <WindowTab ov={ov} cid={cid} role={role} busy={busy} act={act} />}
          {tab === 'notice' && <NoticeTab ov={ov} cid={cid} role={role} busy={busy} act={act} />}
          {tab === 'outcome' && <OutcomeTab ov={ov} cid={cid} role={role} busy={busy} act={act} latestRestoration={latestRestoration} />}
        </>
      )}
    </div>
  )
}

function StatusChip({ label, value, tone }: { label: string; value: string; tone: any }) {
  return (
    <div className="renewal-chip">
      <span className="muted">{label}</span>
      <Badge tone={tone}>{value}</Badge>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* ① 合同期限与约定                                                    */
/* ------------------------------------------------------------------ */
function TermsTab({ ov, cid, role, busy, act }: { ov: RenewalOverview; cid: string; role: string; busy: string | null; act: any }) {
  const t = ov.terms
  const canEdit = role === 'officer'
  const [form, setForm] = useState<any>({
    calendar: t?.calendar ?? 'hongji',
    expiry_date: t?.expiry_date ?? '2026-12-31',
    window_start_day: t?.window_start_day ?? 10,
    window_end_day: t?.window_end_day ?? 20,
    send_strategy: t?.send_strategy ?? 'early',
    delivery_rule: t?.delivery_rule ?? '',
  })
  const [preview, setPreview] = useState<RenewalPlan | null>(ov.plan)
  useEffect(() => { setPreview(ov.plan) }, [ov.plan])
  useEffect(() => {
    if (t) setForm({ calendar: t.calendar, expiry_date: t.expiry_date, window_start_day: t.window_start_day,
      window_end_day: t.window_end_day, send_strategy: t.send_strategy, delivery_rule: t.delivery_rule })
  }, [t])

  async function doPreview() {
    try { const r = await api.renewalPreview(form); setPreview(r.plan) } catch (e: any) { toast(e.message, 'error', 7000) }
  }
  async function save() {
    await act('terms', () => api.renewalSetTerms(cid, { ...form, receiver_script: t ? undefined : [] }),
      '合同期限与约定已保存（双方确认的虚构约定）')
  }

  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 420px', alignItems: 'start' }}>
      <div className="card card-pad">
        <div className="card-title">合同期限与续约约定（虚构）</div>
        <div className="field-hint" style={{ marginBottom: 12 }}>
          录入双方确认的到期日、通知允许窗（按对方公司日历计的工作日编号，末日包含）、对方日历与送达判据。
          不依赖签署扩展；日历为固定虚构工作日表，覆盖外的月份拒绝猜测节假日。
        </div>
        <div className="grid grid-2" style={{ gap: 10 }}>
          <Field label="到期日（双方确认）"><input type="date" value={form.expiry_date} disabled={!canEdit}
            onChange={(e) => setForm({ ...form, expiry_date: e.target.value })} /></Field>
          <Field label="对方工作日历">
            <select value={form.calendar} disabled={!canEdit} onChange={(e) => setForm({ ...form, calendar: e.target.value })}>
              {Object.entries(ov.calendars).map(([k, v]) => <option key={k} value={k}>{v.name}</option>)}
            </select>
          </Field>
          <Field label="通知窗开始（第 N 个对方工作日）"><input type="number" min={1} value={form.window_start_day} disabled={!canEdit}
            onChange={(e) => setForm({ ...form, window_start_day: Number(e.target.value) })} /></Field>
          <Field label="通知窗末日（第 N 个对方工作日，末日包含）"><input type="number" min={1} value={form.window_end_day} disabled={!canEdit}
            onChange={(e) => setForm({ ...form, window_end_day: Number(e.target.value) })} /></Field>
          <Field label="执行策略（开发者确定）">
            <select value={form.send_strategy} disabled={!canEdit} onChange={(e) => setForm({ ...form, send_strategy: e.target.value })}>
              <option value="early">{ov.strategy_label.early}</option>
              <option value="late">{ov.strategy_label.late}</option>
            </select>
          </Field>
        </div>
        <Field label="送达判据（虚构约定）">
          <textarea rows={3} value={form.delivery_rule} disabled={!canEdit}
            onChange={(e) => setForm({ ...form, delivery_rule: e.target.value })}
            placeholder="留空则用默认判据：窗口内由对方模拟收件端确认收到方为有效送达" />
        </Field>
        {canEdit && (
          <div className="flex gap-8 wrap">
            <Button size="sm" variant="secondary" onClick={doPreview}>按当前输入重新核算</Button>
            <Button onClick={save} disabled={busy === 'terms'}>{busy === 'terms' ? '保存中…' : '保存期限与约定'}</Button>
          </div>
        )}
        <div className="field-hint mt-12">
          策略说明：早发在窗口开始就发，较早拿送达证据、失败补办余量更大；晚发留到距末日还余 2 个对方工作日的执行点，
          延长内部撤销未发动作的时间，但减少末期拒收/未知的恢复余量。业务负责人可随时在未发前撤销批准。
        </div>
      </div>
      <div className="card card-pad">
        <div className="card-title">窗口核算预览</div>
        {preview ? <PlanPreview plan={preview} /> : <div className="muted">录入期限后显示。</div>}
        {ov.terms && ov.terms.version > 1 && <Badge tone="amber" style={{ marginTop: 8 }}>条款已更正 v{ov.terms.version}</Badge>}
      </div>
    </div>
  )
}

function PlanPreview({ plan }: { plan: RenewalPlan }) {
  return (
    <div>
      <div className="kv-grid" style={{ marginBottom: 10 }}>
        <dt>对方日历</dt><dd>{plan.calendar_name}</dd>
        <dt>到期日</dt><dd>{plan.expiry}</dd>
        <dt>通知窗</dt><dd>第 {plan.window_start_day} 至 {plan.window_end_day} 个对方工作日 · {plan.window_start} → {plan.window_end}（末日包含）</dd>
        <dt>执行策略</dt><dd>{plan.strategy_label}</dd>
        <dt>计划发出</dt><dd><b>{plan.planned_send_date}</b>（{plan.planned_send_desc}）</dd>
        <dt>送达判据</dt><dd className="muted" style={{ fontSize: 12 }}>{plan.delivery_rule}</dd>
      </div>
      <div className="window-grid">
        {plan.window_days.map((d) => (
          <div key={d.day} className={cn('window-day', d.is_planned_send && 'window-day-plan', d.is_window_end && 'window-day-end', d.is_window_start && 'window-day-start')}>
            <div className="wd-no">第{d.day}日</div>
            <div className="wd-date">{d.date.slice(5)}<span className="muted"> 周{d.weekday}</span></div>
            {d.is_planned_send && <span className="wd-tag">发件</span>}
            {d.is_window_end && !d.is_planned_send && <span className="wd-tag wd-tag-end">末日</span>}
          </div>
        ))}
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* ② 工作日窗预览（对比不同对方日历）                                   */
/* ------------------------------------------------------------------ */
function WindowTab({ ov, busy, act }: { ov: RenewalOverview; cid: string; role: string; busy: string | null; act: any }) {
  const [calB, setCalB] = useState('mingjiang')
  const [preview, setPreview] = useState<any>(null)
  const calendars = Object.keys(ov.calendars)
  async function compare() {
    if (!ov.terms) { toast('请先在①录入期限', 'error'); return }
    const a = ov.terms
    const rA = await api.renewalPreview({ calendar: a.calendar, expiry_date: a.expiry_date, window_start_day: a.window_start_day, window_end_day: a.window_end_day, send_strategy: a.send_strategy })
    const rB = await api.renewalPreview({ calendar: calB, expiry_date: a.expiry_date, window_start_day: a.window_start_day, window_end_day: a.window_end_day, send_strategy: a.send_strategy })
    setPreview({ a: rA.plan, b: rB.plan })
  }
  return (
    <div className="card card-pad">
      <div className="card-title">同一约定、不同对方日历：工作日窗与发件日随日历平移</div>
      <div className="field-hint" style={{ marginBottom: 10 }}>
        日历为固定虚构工作日表（覆盖 2026-11 / 2026-12 / 2027-01）；覆盖外的月份系统拒绝猜测节假日。
        下方以当前合同约定为基准，对比另一个对方日历的核算结果。
      </div>
      <div className="flex gap-8 wrap center" style={{ marginBottom: 12 }}>
        <span className="muted">对比对方日历：</span>
        <select value={calB} onChange={(e) => setCalB(e.target.value)} style={{ maxWidth: 320 }}>
          {calendars.map((k) => <option key={k} value={k}>{ov.calendars[k].name}</option>)}
        </select>
        <Button size="sm" variant="secondary" onClick={compare}>对比核算</Button>
      </div>
      {ov.plan && <div className="renewal-callout">当前合同：{ov.plan.calendar_name} · 第{ov.plan.window_start_day}个对方工作日 = {ov.plan.window_start}，末日 = {ov.plan.window_end}，计划发件 {ov.plan.planned_send_date}。</div>}
      {preview && (
        <div className="grid grid-2" style={{ marginTop: 12 }}>
          <div className="card card-pad" style={{ boxShadow: 'none' }}>
            <div className="card-title" style={{ fontSize: 14 }}>{preview.a.calendar_name}</div>
            <PlanPreview plan={preview.a} />
          </div>
          <div className="card card-pad" style={{ boxShadow: 'none' }}>
            <div className="card-title" style={{ fontSize: 14 }}>{preview.b.calendar_name}</div>
            <PlanPreview plan={preview.b} />
          </div>
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* ③ 业务批准 · 通知与送达案件                                          */
/* ------------------------------------------------------------------ */
function NoticeTab({ ov, cid, role, busy, act }: { ov: RenewalOverview; cid: string; role: string; busy: string | null; act: any }) {
  const decision = ov.decision
  const notice = ov.notice
  const isApprover = role === 'approver'
  const isAdmin = role === 'officer'
  const [note, setNote] = useState('')
  const [basis, setBasis] = useState('')
  const [renewNote, setRenewNote] = useState('业务决定按约到期续约（不发送不续约通知）')
  const [opDate, setOpDate] = useState('')
  const [restoreReason, setRestoreReason] = useState('经营调整，拟继续合作')
  const [queryResult, setQueryResult] = useState<any>(null)
  const [qBusy, setQBusy] = useState(false)

  const defaultOpDate = notice?.planned_send_date || ov.plan?.planned_send_date || ''

  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 460px', alignItems: 'start' }}>
      <div className="grid gap-14">
        {/* 业务决定 */}
        <div className="card card-pad">
          <div className="card-title">业务负责人决定（不替企业作商业选择）</div>
          {!decision ? (
            <div>
              <div className="field-hint" style={{ marginBottom: 10 }}>业务负责人作出续约或不续约决定；平台不会据此自动执行，须由合约管理员核依据并批准。</div>
              <div className="grid grid-2" style={{ gap: 10 }}>
                <Button variant="danger" disabled={!isApprover || busy === 'dec-nonrenew'}
                  onClick={() => act('dec-nonrenew', () => api.renewalDecide(cid, { intent: 'non_renew', note: note || '业务决定到期不再续约' }), '已记录不续约业务决定，等待管理员核依据批准')}>
                  {busy === 'dec-nonrenew' ? '提交中…' : '作出“不续约”决定'}
                </Button>
                <Button variant="success" disabled={!isApprover || busy === 'dec-renew'}
                  onClick={() => act('dec-renew', () => api.renewalDecide(cid, { intent: 'renew', note: renewNote }), '已记录续约业务决定，等待管理员核依据批准')}>
                  {busy === 'dec-renew' ? '提交中…' : '作出“续约”决定'}
                </Button>
              </div>
              {!isApprover && <div className="field-hint mt-8">当前身份不是业务负责人，只能查看。请切换为 approver 账号作出决定。</div>}
              <Field label="决定附言（可选）"><input value={note} onChange={(e) => setNote(e.target.value)} placeholder="例如：本项目已结项，到期不再续约" /></Field>
            </div>
          ) : (
            <div>
              <div className="kv-grid" style={{ marginBottom: 8 }}>
                <dt>决定</dt><dd><Badge tone={decision.intent === 'non_renew' ? 'red' : 'green'}>{INTENT_LABEL[decision.intent]}</Badge></dd>
                <dt>状态</dt><dd>{DECISION_LABEL[decision.status] || decision.status}</dd>
                <dt>决定人 / 时间</dt><dd>{decision.decided_by_name} · {decision.decided_on}</dd>
                {decision.note && <><dt>附言</dt><dd>{decision.note}</dd></>}
                {decision.approved_at && <><dt>管理员批准</dt><dd>{decision.approved_by_name} · {fmtTime(decision.approved_at)}</dd></>}
                {decision.basis && <><dt>核依据</dt><dd className="muted" style={{ fontSize: 12 }}>{decision.basis}</dd></>}
              </div>
              {decision.status === 'proposed' && isAdmin && (
                <div style={{ borderTop: '1px dashed var(--line)', paddingTop: 10 }}>
                  <Field label="管理员核依据（到期日 / 对方工作日窗 / 送达判据一致）">
                    <input value={basis} onChange={(e) => setBasis(e.target.value)} placeholder="留空使用默认核验说明" />
                  </Field>
                  <Button disabled={busy === 'approve'} onClick={() => act('approve', () => api.renewalApprove(cid, { basis }), '管理员已核依据并批准决定')}>
                    {busy === 'approve' ? '批准中…' : '核依据并批准（不续约将生成待发通知）'}
                  </Button>
                </div>
              )}
              {decision.status === 'proposed' && !isAdmin && <div className="field-hint">等待合约管理员核依据批准。</div>}
              {(decision.status === 'approved' || decision.status === 'proposed') && decision.intent === 'non_renew' && notice?.status === 'approved_pending_send' && (
                <div style={{ borderTop: '1px dashed var(--line)', paddingTop: 10, marginTop: 8 }}>
                  <div className="renewal-callout" style={{ marginBottom: 8 }}>尚未发出：业务负责人可在发件前撤销批准，平台不会产生任何外部动作。</div>
                  <Button size="sm" variant="warning" disabled={busy === 'cancel'} onClick={() => act('cancel', () => api.renewalCancel(cid, {}), '已撤销未发的不续约批准（发件前，零外部动作）')}>
                    {busy === 'cancel' ? '撤销中…' : '发件前撤销批准'}
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>

        {/* 通知执行与送达案件 */}
        {notice && (
          <div className="card card-pad">
            <div className="card-title">不续约通知案件 <Badge tone={notice.status === 'delivered' ? 'green' : 'amber'}>{NOTICE_LABEL[notice.status] || notice.status}</Badge></div>
            <div className="kv-grid" style={{ marginBottom: 10 }}>
              <dt>通知号</dt><dd><code className="mono">#{notice.notice_no}</code>（同一通知号下补办，不换号）</dd>
              <dt>策略</dt><dd>{notice.strategy_label}</dd>
              <dt>计划发出</dt><dd>{notice.planned_send_date}（第{notice.planned_send_day}个对方工作日）</dd>
              <dt>窗口</dt><dd>第 {notice.window_start_day}–{notice.window_end_day} 个对方工作日</dd>
              <dt>送达判据</dt><dd className="muted" style={{ fontSize: 12 }}>{notice.delivery_rule}</dd>
            </div>
            {notice.risk_criteria_changed === 1 && <Badge tone="amber" style={{ marginBottom: 10 }}>⚠ 送达判据/日历已更正：本通知尚未结定，注意已发风险；历史证明保原内容</Badge>}

            <AttemptTable attempts={notice.attempts} />

            {notice.status !== 'cancelled_before_send' && notice.status !== 'restored' && notice.status !== 'expired_no_proof' && (
              <div className="renewal-exec" style={{ marginTop: 12 }}>
                <div className="field-hint" style={{ marginBottom: 6 }}>按执行策略推进（业务日可手填以复现样例；调用即模拟到该业务日）：</div>
                <div className="flex gap-8 wrap">
                  <input type="date" value={opDate || defaultOpDate} onChange={(e) => setOpDate(e.target.value)} style={{ maxWidth: 180 }} />
                  <Button size="sm" variant="secondary" disabled={busy === 'run'} onClick={() => act('run', () => api.renewalRunExecutor(cid, { on_date: opDate || defaultOpDate }), '已按执行策略推进到该业务日')}>
                    {busy === 'run' ? '推进中…' : '推进到该日（发件器）'}
                  </Button>
                  <Button size="sm" variant="secondary" disabled={busy === 'tick'} onClick={() => act('tick', () => api.renewalReceiverTick(cid, { on_date: opDate || defaultOpDate }), '模拟收件端已回执到期尝试')}>
                    {busy === 'tick' ? '回执中…' : '模拟收件端回执（送达/拒收/未知）'}
                  </Button>
                  <Button size="sm" variant="secondary" disabled={qBusy} onClick={() => {
                    setQBusy(true)
                    api.renewalQueryStatus(cid, {}).then((r) => { setQueryResult(r); toast('已按原通知号查询原结果', 'success') })
                      .catch((e) => toast(e.message, 'error')).finally(() => setQBusy(false))
                  }}>
                    {qBusy ? '查询中…' : '按原通知号查状态'}
                  </Button>
                </div>
                {(notice.status === 'refused' || notice.status === 'unknown' || notice.status === 'sent_waiting') && (
                  <div className="flex gap-8 wrap mt-8">
                    <input type="date" value={opDate || defaultOpDate} onChange={(e) => setOpDate(e.target.value)} style={{ maxWidth: 180 }} />
                    <Button size="sm" variant="warning" disabled={busy === 'resend'} onClick={() => act('resend', () => api.renewalResend(cid, { on_date: opDate || defaultOpDate }), '已在窗口内按原通知号补办（不换号）')}>
                      {busy === 'resend' ? '补办中…' : '窗口内原号补办'}
                    </Button>
                  </div>
                )}
              </div>
            )}
            {queryResult && (
              <div className="renewal-callout" style={{ marginTop: 10 }}>
                <b>原通知 #{queryResult.notice_no} 查询：</b>{queryResult.guidance}
                <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                  {queryResult.attempts.map((a: any) => `第${a.attempt_no}次 发${a.sent_on}→${a.status}${a.valid_delivery ? '(合格)' : ''}`).join('；') || '尚无发送尝试'}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* 右侧：模拟收件端 / 恢复请求 */}
      <div className="grid gap-14">
        <div className="card card-pad">
          <div className="card-title">对方模拟收件端</div>
          <div className="field-hint" style={{ marginBottom: 8 }}>
            虚构约定：通知在窗口内由对方模拟收件端确认收到才有效。发出、接口接受、真正送达分开记录；未知不能换号轰炸，先查原结果。
          </div>
          {notice ? (
            <div className="kv-grid">
              <dt>通知状态</dt><dd><Badge tone={notice.status === 'delivered' ? 'green' : 'amber'}>{NOTICE_LABEL[notice.status] || notice.status}</Badge></dd>
              <dt>有效送达</dt><dd>{notice.valid_delivery_attempt ? <Badge tone="green">已取得（attempt {notice.valid_delivery_attempt.slice(0, 10)}…）</Badge> : <Badge tone="red">尚无合格送达证据</Badge>}</dd>
            </div>
          ) : <div className="muted">尚无通知。</div>}
          {notice && (
            <div className="renewal-callout mt-8" style={{ fontSize: 12 }}>
              回执由对方模拟收件端按合同脚本产生：送达 / 拒收 / 未知。请切换到 counterparty 账号在「对方模拟收件端」触发回执；
              跨业务日推进请在「通知与送达案件」中手填业务日后点“模拟收件端回执”。
            </div>
          )}
          {ov.restoration_requests.length > 0 && (
            <div style={{ borderTop: '1px dashed var(--line)', paddingTop: 10, marginTop: 10 }}>
              <div className="card-title" style={{ fontSize: 13.5 }}>恢复合作请求</div>
              {ov.restoration_requests.map((r) => (
                <div key={r.id} className="restoration-row">
                  <Badge tone={r.status === 'agreed' ? 'green' : r.status === 'refused' ? 'red' : 'amber'}>
                    {r.status === 'agreed' ? '对方同意恢复' : r.status === 'refused' ? '对方拒绝恢复' : '待对方答复'}
                  </Badge>
                  <span className="muted" style={{ fontSize: 12 }}>{r.reason}</span>
                </div>
              ))}
              {notice?.status === 'delivered' && !ov.restoration_requests.some((r) => r.status === 'pending') && (
                <div style={{ marginTop: 8 }}>
                  <Field label="企业改主意：请求对方同意恢复合作（已送达不续约不可单方撤回）">
                    <input value={restoreReason} onChange={(e) => setRestoreReason(e.target.value)} />
                  </Field>
                  <Button size="sm" variant="warning" disabled={busy === 'restore-req'} onClick={() => act('restore-req', () => api.renewalRequestRestoration(cid, { reason: restoreReason }), '已向对方提出恢复请求（同意前不续约送达效力继续）')}>
                    向对方提出恢复请求
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
        <div className="card card-pad">
          <div className="card-title">模拟收件端回执脚本（演示）</div>
          <div className="field-hint" style={{ marginBottom: 8 }}>
            设定**后续**发送尝试的模拟回执（按顺序取用，用尽后默认送达）。仅影响尚未回执的未来尝试，不改条款版本、不产生发送/送达事实。
            已发出的尝试其回执已冻结。
          </div>
          <ReceiverScriptBox cid={cid} busy={busy} act={act} />
        </div>
        <div className="card card-pad">
          <div className="card-title">送达判据 / 日历更正</div>
          <div className="field-hint" style={{ marginBottom: 8 }}>
            更正只影响尚未结定的动作并提示已发风险；已发出的送达证明保原内容（attempts 的判据快照不改写）。
          </div>
          <CorrectBox cid={cid} busy={busy} act={act} calendars={ov.calendars} />
        </div>
      </div>
    </div>
  )
}

function AttemptTable({ attempts }: { attempts: any[] }) {
  if (!attempts.length) return <div className="muted" style={{ fontSize: 12.5 }}>尚未发出任何通知尝试。</div>
  return (
    <table className="ops-table">
      <thead><tr><th>#</th><th>发出</th><th>回执日</th><th>结果</th><th>送达证据</th></tr></thead>
      <tbody>
        {attempts.map((a) => (
          <tr key={a.id}>
            <td>{a.attempt_no}</td>
            <td>{a.sent_on}</td>
            <td>{a.result_on}</td>
            <td><Badge tone={a.status === 'delivered' ? 'green' : a.status === 'refused' ? 'red' : a.status === 'unknown' ? 'amber' : 'gray'}>{a.status}</Badge></td>
            <td>{a.valid_delivery ? <Badge tone="green">合格送达</Badge> : <span className="muted">—</span>}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function ReceiverScriptBox({ cid, busy, act }: { cid: string; busy: string | null; act: any }) {
  const [items, setItems] = useState<string[]>(['delivered'])
  function addItem(kind: string) { setItems((x) => [...x, kind]) }
  return (
    <div>
      <div className="flex gap-6 wrap" style={{ marginBottom: 8 }}>
        {items.map((k, i) => (
          <Badge key={i} tone={k === 'delivered' ? 'green' : k === 'refused' ? 'red' : 'amber'}>
            #{i + 1} {k}
            <button className="btn-link danger" style={{ marginLeft: 6, fontSize: 11 }} onClick={() => setItems((x) => x.filter((_, j) => j !== i))}>×</button>
          </Badge>
        ))}
        {items.length === 0 && <span className="muted" style={{ fontSize: 12 }}>空（默认全部送达）</span>}
      </div>
      <div className="flex gap-6 wrap">
        <Button size="sm" variant="secondary" onClick={() => addItem('delivered')}>+送达</Button>
        <Button size="sm" variant="secondary" onClick={() => addItem('refused')}>+拒收</Button>
        <Button size="sm" variant="secondary" onClick={() => addItem('unknown')}>+未知</Button>
        <Button size="sm" onClick={() => act('script', () => api.renewalReceiverScript(cid, { receiver_script: items }), '已设定未来模拟回执脚本')} disabled={busy === 'script'}>
          {busy === 'script' ? '保存中…' : '保存脚本'}
        </Button>
      </div>
    </div>
  )
}

function CorrectBox({ cid, busy, act, calendars }: { cid: string; busy: string | null; act: any; calendars: any }) {
  const [rule, setRule] = useState('')
  const [cal, setCal] = useState('')
  return (
    <div>
      <Field label="更正送达判据（留空不改）"><textarea rows={2} value={rule} onChange={(e) => setRule(e.target.value)} placeholder="例如：更正为须书面回执确认" /></Field>
      <Field label="更正对方日历（补错，留空不改）">
        <select value={cal} onChange={(e) => setCal(e.target.value)}>
          <option value="">— 不改 —</option>
          {Object.entries(calendars).map(([k, v]: any) => <option key={k} value={k}>{v.name}</option>)}
        </select>
      </Field>
      <Button size="sm" variant="secondary" disabled={busy === 'correct'} onClick={() => {
        const body: any = {}
        if (rule.trim()) body.delivery_rule = rule.trim()
        if (cal) body.calendar = cal
        if (!body.delivery_rule && !body.calendar) { toast('至少填写一项更正', 'error'); return }
        act('correct', () => api.renewalCorrect(cid, body), '更正已保存（仅影响未结定动作，历史证明保原内容）')
      }}>{busy === 'correct' ? '保存中…' : '保存更正'}</Button>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/* ④ 结果认定与边界                                                    */
/* ------------------------------------------------------------------ */
function OutcomeTab({ ov, cid, role, busy, act, latestRestoration }: { ov: RenewalOverview; cid: string; role: string; busy: string | null; act: any; latestRestoration: any }) {
  const canAdmin = role === 'officer'
  const notice = ov.notice
  const outcome = ov.outcome
  const validAttempt = notice?.valid_delivery_attempt
  const [confirmOutcome, setConfirmOutcome] = useState<string | null>(null)

  function choose(outcomeKey: string) {
    setConfirmOutcome(outcomeKey)
  }
  async function doAdjudicate() {
    if (!confirmOutcome) return
    await act('adjudicate', () => api.renewalAdjudicate(cid, { outcome: confirmOutcome }), `结果已认定：${OUTCOME_LABEL[confirmOutcome]}`)
    setConfirmOutcome(null)
  }

  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0,1fr) 440px', alignItems: 'start' }}>
      <div className="card card-pad">
        <div className="card-title">合同最终结果认定（合约管理员）</div>
        <div className="field-hint" style={{ marginBottom: 12 }}>
          合同结果由合约管理员确认：有效不续 / 已续 / 仍待核，并给业务明确下一步。
          认定依据必须指向真实送达时刻；接口已接受或未知回执不能作为送达。
        </div>
        <div className="grid grid-3" style={{ gap: 10, marginBottom: 12 }}>
          <OutcomeButton className="outcome-card outcome-green" active={outcome?.outcome === 'effective_non_renew'} disabled={!canAdmin}
            title="有效不续" desc="窗口内已取得合格送达，且未被合意恢复"
            badge={validAttempt ? '有合格送达证据' : '缺送达证据（将被拒）'}
            onClick={() => choose('effective_non_renew')} />
          <OutcomeButton className="outcome-card outcome-gray" active={outcome?.outcome === 'auto_renewed'} disabled={!canAdmin}
            title="已续约" desc="无合格不续送达，按约定自动续约"
            badge={validAttempt ? '已有合格送达（不可擅自认定）' : '无合格送达'}
            onClick={() => choose('auto_renewed')} />
          <OutcomeButton className="outcome-card outcome-amber" active={outcome?.outcome === 'pending_review'} disabled={!canAdmin}
            title="仍待核" desc="证据不足/状态未知，不得当作已送达"
            badge="列可能自动续约"
            onClick={() => choose('pending_review')} />
        </div>
        {!canAdmin && <div className="field-hint">仅合约管理员（officer）可确认结果。</div>}
        {outcome && (
          <div className="renewal-callout">
            <b>当前认定：{OUTCOME_LABEL[outcome.outcome] || outcome.outcome}</b> · {fmtTime(outcome.adjudged_at)}
            <div className="mt-8" style={{ fontSize: 13 }}>下一步：{outcome.next_step}</div>
            {outcome.basis?.valid_delivery && (
              <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                依据送达：通知尝试第 {outcome.basis.valid_delivery.attempt_no} 次，发 {outcome.basis.valid_delivery.sent_on}，
                对方模拟收件端确认于 {outcome.basis.valid_delivery.result_on}（窗口 {outcome.basis.window?.join('–')} 个工作日内）。
              </div>
            )}
          </div>
        )}
      </div>

      <div className="card card-pad">
        <div className="card-title">边界：一旦有效送达不能再单方撤销</div>
        <ul className="boundary-list">
          <li>建一条“不续约待办”并不能阻止续约；必须取得窗口内合格送达证据。</li>
          <li>发出 / 接口接受 / 真正送达分开记录；接口已接受、未知回执都不等于送达。</li>
          <li>有效送达后不续约不可单方撤回；企业改主意须对方另行同意恢复（见③恢复请求）。</li>
          <li>未知回执不换号轰炸：先按原通知号查状态，窗口内对原号补办。</li>
          <li>正文与目标主体、合同号、期限说明固定到发件；不因联系人改名自动改已发通知。</li>
        </ul>
        {latestRestoration && (
          <div className="renewal-callout" style={{ marginTop: 10 }}>
            最近一次恢复请求：<Badge tone={latestRestoration.status === 'agreed' ? 'green' : latestRestoration.status === 'refused' ? 'red' : 'amber'}>{latestRestoration.status}</Badge>
            {latestRestoration.status === 'refused' && <span> 对方拒绝恢复 → 已送达不续约继续有效。</span>}
            {latestRestoration.status === 'agreed' && <span> 双方合意恢复 → 原送达事实保留但被合意取代。</span>}
            {latestRestoration.status === 'pending' && <span> 待对方答复 → 同意前不续约送达效力继续。</span>}
          </div>
        )}
      </div>

      <ConfirmOutcomeDialog open={!!confirmOutcome} outcome={confirmOutcome} onCancel={() => setConfirmOutcome(null)} onConfirm={doAdjudicate} busy={busy === 'adjudicate'} validAttempt={validAttempt} />
    </div>
  )
}

function ConfirmOutcomeDialog({ open, outcome, onCancel, onConfirm, busy, validAttempt }: { open: boolean; outcome: string | null; onCancel: () => void; onConfirm: () => void; busy: boolean; validAttempt: any }) {
  if (!outcome) return <Modal open={false} onClose={onCancel} title="">{null}</Modal>
  const label = OUTCOME_LABEL[outcome] || outcome
  return (
    <Modal open={open} onClose={onCancel} title={`确认认定：${label}`}
      footer={<><Button variant="ghost" onClick={onCancel} disabled={busy}>取消</Button><Button onClick={onConfirm} disabled={busy}>{busy ? '认定中…' : '确认认定'}</Button></>}>
      <div className="confirm-message">
        {outcome === 'effective_non_renew' && (validAttempt
          ? <span>将依据真实送达时刻认定有效不续。已送达后不可单方撤销。</span>
          : <span className="problem-error">尚无合格送达证据，服务端会拒绝该认定（接口已接受≠送达）。</span>)}
        {outcome === 'auto_renewed' && <span>按约定合同自动续约。若已存在合格送达证据，服务端会拒绝擅自认定已续约。</span>}
        {outcome === 'pending_review' && <span>证据不足或未知，列为仍待核（可能自动续约），不擅自下结论。</span>}
      </div>
    </Modal>
  )
}

function OutcomeButton({ className, active, disabled, title, desc, badge, onClick }: {
  className: string; active: boolean; disabled: boolean; title: string; desc: string; badge: string; onClick: () => void
}) {
  return (
    <button type="button" className={cn(className, active && 'active')} disabled={disabled} onClick={onClick}>
      <div className="oc-title">{title}</div>
      <div className="oc-desc">{desc}</div>
      <div className="oc-badge">{badge}</div>
    </button>
  )
}

/* ------------------------------------------------------------------ */
/* 对方模拟端视图                                                      */
/* ------------------------------------------------------------------ */
function CounterPanel({ ov, cid, load, pendingRestoration }: { ov: RenewalOverview; cid: string; load: () => Promise<void>; pendingRestoration: any }) {
  const notice = ov.notice
  const [busy, setBusy] = useState<string | null>(null)
  async function act(fn: () => Promise<any>, ok: string) {
    setBusy(ok); try { await fn(); toast(ok, 'success'); await load() } catch (e: any) { toast(e.message, 'error') } finally { setBusy(null) }
  }
  return (
    <div className="grid gap-14" style={{ gridTemplateColumns: 'minmax(0,1fr) 420px', alignItems: 'start' }}>
      <div className="card card-pad">
        <div className="card-title">对方模拟收件端 · 不续约通知</div>
        {!notice ? <div className="muted">我方尚未就该合同办理不续约通知。</div> : (
          <>
            <div className="kv-grid" style={{ marginBottom: 10 }}>
              <dt>通知号</dt><dd>#{notice.notice_no}</dd>
              <dt>状态</dt><dd><Badge tone={notice.status === 'delivered' ? 'green' : 'amber'}>{NOTICE_LABEL[notice.status] || notice.status}</Badge></dd>
              <dt>有效送达</dt><dd>{notice.valid_delivery_attempt ? <Badge tone="green">已确认收到</Badge> : <Badge tone="red">尚未确认收到</Badge>}</dd>
            </div>
            <AttemptTable attempts={notice.attempts} />
            <div className="field-hint mt-8">通知正文已固定：目标主体 {ov.contract.party_b}、合同号 {ov.contract.code}、期限说明随发件冻结；联系人改名不会改已发通知。</div>
            {(notice.status === 'refused' || notice.status === 'unknown') && (
              <div className="renewal-callout mt-12">本通知当前结果：{NOTICE_LABEL[notice.status]}。请在窗口内由我方按原通知号补办；未知不得换号。</div>
            )}
          </>
        )}
      </div>
      <div className="card card-pad">
        <div className="card-title">恢复合作请求</div>
        {pendingRestoration ? (
          <div>
            <div className="renewal-callout" style={{ marginBottom: 10 }}>企业请求恢复合作：{pendingRestoration.reason}。未同意前不续约送达效力继续。</div>
            <div className="flex gap-8">
              <Button variant="success" disabled={busy === 'agree'} onClick={() => act(() => api.renewalRespondRestoration(cid, pendingRestoration.id, { decision: 'agree' }), '已同意恢复：双方合意继续合作')}>同意恢复</Button>
              <Button variant="danger" disabled={busy === 'refuse'} onClick={() => act(() => api.renewalRespondRestoration(cid, pendingRestoration.id, { decision: 'refuse' }), '已拒绝恢复：不续约继续有效')}>拒绝恢复</Button>
            </div>
          </div>
        ) : <div className="muted">暂无待答复的恢复请求。</div>}
      </div>
    </div>
  )
}
