// 前端与后端共享的松散类型（后端返回以 JSON 为准，这里只约束常用字段）

export type Role = 'officer' | 'legal' | 'approver' | 'counterparty'

export interface Account {
  id: string
  username: string
  password?: string
  display_name: string
  role: Role
  org: string
}

export interface ContractSummary {
  id: string
  code: string
  title: string
  party_a: string
  party_b: string
  status: 'drafting' | 'negotiating' | 'ready_to_finalize' | 'finalized' | 'terminated' | string
  demo_tag: string | null
  work_revision: number
  created_at: string
  updated_at: string
  package_count: number
  unread_count: number
  readiness_ready: boolean
  current_hash: string
  renewal?: RenewalBadge
}

export interface ClauseRow {
  id: string
  contract_id: string
  position: number
  title: string
  text: string
  created_at: string
  updated_at: string
}

export interface VariableRow {
  id: string
  contract_id: string
  key: string
  label: string
  kind: 'amount' | 'term' | 'date' | 'ratio' | 'text' | string
  value: string
  unit: string
  source_clause_id: string | null
}

export interface LegalNote {
  id: string
  contract_id: string
  clause_id: string | null
  author_id: string
  author_name?: string
  risk_level: 'high' | 'medium' | 'low' | string
  category: string
  content: string
  suggestion: string
  status: 'open' | 'addressed' | 'rejected' | string
  created_at: string
  updated_at: string
}

export interface ReviewRound {
  id: string
  contract_id: string
  seq: number
  submitted_by: string
  submitted_by_name?: string
  submitted_at: string
  work_revision: number
  work_hash: string
  legal_status: 'pending' | 'cleared' | 'flagged' | string
  legal_by?: string | null
  legal_by_name?: string
  legal_at?: string | null
  legal_comment?: string
  decision: 'pending' | 'approved' | 'changes_requested' | string
  decision_by?: string | null
  decision_by_name?: string
  decision_at?: string | null
  decision_comment?: string
}

export interface AcceptanceInfo {
  id: string
  contract_id: string
  side: 'A' | 'B'
  account_id: string
  account_name?: string
  snapshot_id: string
  package_id: string | null
  content_hash: string
  round_no: number | null
  comment: string
  superseded: number
  created_at: string
}

export interface Readiness {
  ready: boolean
  hash: string | null
  latest_snapshot_id: string | null
  latest_seq?: number
  a: AcceptanceInfo | null
  b: AcceptanceInfo | null
}

export interface PackageBrief {
  id: string
  contract_id: string
  direction: 'outbound' | 'inbound'
  sender_side: 'A' | 'B'
  recipient_side: 'A' | 'B'
  format: 'full' | 'delta' | string
  round_no: number
  status: string
  summary: string
  created_at: string
  payload_hash?: string | null
  baseline_hash?: string | null
  result_hash?: string | null
  applied_snapshot_id?: string | null
  applied_at?: string | null
  withdrawn_at?: string | null
  payload_stats: {
    clause_count?: number
    clause_text_chars?: number
    op_count?: number
    ops_text_chars?: number
    payload_chars?: number
  }
  note?: string
}

export interface VersionSide {
  snapshot_id: string
  seq: number
  side: string
  kind: string
  hash: string
  created_at: string
  package_id: string | null
  rendered: RenderedClause[]
}

export interface Fact {
  id: string
  seq: number
  kind: string
  account_id: string | null
  account_name?: string
  side?: string | null
  detail: Record<string, any>
  created_at: string
}

export interface ContractDetailInternal {
  view: 'internal'
  contract: ContractSummary & {
    owner_id: string
    base_snapshot_id: string | null
    exited_by?: string | null
    exit_reason?: string | null
    exited_at?: string | null
  }
  clauses: ClauseRow[]
  variables: VariableRow[]
  notes: LegalNote[]
  review_rounds: ReviewRound[]
  readiness: Readiness
  timeline: Fact[]
  inbox: {
    contract_id: string
    recipient_side: string
    current_snapshot_id: string | null
    baseline_hash: string | null
    cleared: number
    updated_at: string
  } | null
  supplement_requested: boolean
  final: { id: string; content_hash: string; finalized_at: string; a_acceptance_id: string; b_acceptance_id: string } | null
  inbound_packages: PackageBrief[]
  outbound_packages?: PackageBrief[]
}

export interface ContractDetailExternal {
  view: 'counterparty'
  contract: Pick<ContractSummary, 'id' | 'code' | 'title' | 'party_a' | 'party_b' | 'status' | 'created_at' | 'updated_at'>
  readiness: Readiness
  inbox: {
    contract_id: string
    recipient_side: string
    current_snapshot_id: string | null
    baseline_hash: string | null
    cleared: number
    updated_at: string
  }
  packages: PackageBrief[]
  timeline: Fact[]
  external_notice: string
}

export type ContractDetail = ContractDetailInternal | ContractDetailExternal

export interface Problem {
  code: string
  severity: 'error' | 'warning'
  message: string
  clause_id?: string | null
  target_id?: string
  variable_key?: string
  [k: string]: any
}

export interface DiffSegment {
  op: 'equal' | 'add' | 'del'
  text: string
}

export interface ClauseDiff {
  id: string
  old_no: number
  new_no: number
  old_title: string
  new_title: string
  field_changes: string[]
  text_diff: DiffSegment[] | null
  title_diff: DiffSegment[] | null
}

export interface AffectedRef {
  source_id: string
  source_title: string
  target_id: string
  target_title: string
  reasons: string[]
  old_label: string | null
  new_label: string | null
  label_changed: boolean
}

export interface VariableChange {
  key: string
  change: 'added' | 'deleted' | 'modified'
  changes?: Record<string, { old: string; new: string }>
  old?: any
  new?: any
  usage_locations?: { clause_id: string; clause_title: string }[]
}

export interface DiffReport {
  added: { id: string; no: number; title: string; text: string }[]
  deleted: { id: string; no: number; title: string; text: string }[]
  modified: ClauseDiff[]
  order_changes: { id: string; title: string; old_no: number; new_no: number }[]
  variable_changes: VariableChange[]
  affected_refs: AffectedRef[]
  edges: { source_id: string; target_id: string }[]
  problems: Problem[]
  summary: {
    added: number
    deleted: number
    modified: number
    reordered: number
    variables_changed: number
    affected_refs: number
    errors: number
  }
  base_snapshot_id?: string | null
  base_hash?: string
  current_hash?: string
  left?: VersionSide
  right?: VersionSide
}

export interface RenderedClause {
  id: string
  no: number
  title: string
  raw_text: string
  text: string
  refs: string[]
  vars: string[]
}

export interface SnapshotDetail {
  snapshot: {
    id: string
    contract_id: string
    seq: number
    side: 'A' | 'B'
    author_id: string | null
    author_name?: string
    kind: string
    format: string | null
    content_hash: string
    package_id: string | null
    parent_snapshot_id: string | null
    round_no: number
    note: string
    created_at: string
  }
  doc: ContractDoc
  rendered: RenderedClause[]
  verification: { hash_match: boolean; problems: Problem[] }
}

export interface ContractDoc {
  spec?: string
  title: string
  party_a: string
  party_b: string
  variables: DocVariable[]
  clauses: { id: string; title: string; text: string }[]
}

export interface DocVariable {
  key: string
  label: string
  kind: string
  value: string
  unit: string
  source_clause_id?: string | null
}

export interface PackageDetail {
  package: PackageBrief
  payload: any
  verification: { ok: boolean; format: string; problems: Problem[]; reconstructed_hash?: string; expected_hash?: string }
}

export interface VerifyReport {
  ok: boolean
  started_at: string
  finished_at: string
  total_checks: number
  passed_checks: number
  metrics: any
  scenarios: ScenarioEntry[]
}

export interface ScenarioCheck {
  name: string
  ok: boolean
  detail: any
}

export interface ScenarioEntry {
  key: string
  title: string
  ok: boolean
  checks: ScenarioCheck[]
  error?: { type: string; message: string; trace?: string } | null
  result?: any
}

/* ---------- 续约 / 不续约通知办理 ---------- */
export interface RenewalWindowDay {
  day: number
  date: string
  weekday: string
  in_window: boolean
  is_planned_send: boolean
  is_window_start: boolean
  is_window_end: boolean
}

export interface RenewalPlan {
  calendar: string
  calendar_name: string
  expiry: string
  window_start_day: number
  window_end_day: number
  window_start: string
  window_end: string
  window_days: RenewalWindowDay[]
  strategy: 'early' | 'late'
  strategy_label: string
  planned_send_day: number
  planned_send_date: string
  planned_send_desc: string
  delivery_deadline: string
  delivery_rule: string
  terms_version: number
}

export interface RenewalTerms {
  contract_id: string
  calendar: string
  expiry_date: string
  window_start_day: number
  window_end_day: number
  delivery_rule: string
  send_strategy: 'early' | 'late'
  version: number
  created_at: string
  updated_at: string
}

export interface RenewalDecision {
  id: string
  intent: 'renew' | 'non_renew'
  status: string
  decided_by: string
  decided_by_name?: string
  decided_on: string
  note: string
  approved_by?: string | null
  approved_by_name?: string
  approved_at?: string | null
  basis?: string | null
}

export interface RenewalAttempt {
  id: string
  attempt_no: number
  sent_on: string
  result_on: string | null
  receiver_result: 'delivered' | 'refused' | 'unknown' | string
  status: 'pending' | 'delivered' | 'refused' | 'unknown' | string
  valid_delivery: number
  receiver_note?: string
  terms_version: number
}

export interface RenewalNotice {
  id: string
  notice_no: number
  status: string
  send_strategy: 'early' | 'late'
  strategy_label: string
  planned_send_day: number
  planned_send_date: string
  calendar: string
  expiry_date: string
  window_start_day: number
  window_end_day: number
  delivery_rule: string
  terms_version: number
  risk_criteria_changed: number
  attempts: RenewalAttempt[]
  valid_delivery_attempt: string | null
  created_at: string
  updated_at: string
}

export interface RenewalRestoration {
  id: string
  notice_id: string
  status: 'pending' | 'agreed' | 'refused' | string
  reason: string
  requested_at: string
  responded_at?: string | null
}

export interface RenewalOverview {
  view: 'renewal'
  role: Role
  contract: { id: string; code: string; title: string; party_a: string; party_b: string; status: string }
  terms: RenewalTerms | null
  plan: RenewalPlan | null
  decision: (RenewalDecision & { criteria_json?: any }) | null
  notice: RenewalNotice | null
  restoration_requests: RenewalRestoration[]
  outcome: { outcome: string; next_step: string; basis: any; adjudged_at: string } | null
  strategy_default: 'early' | 'late'
  strategy_label: Record<string, string>
  calendars: Record<string, { name: string; short: string }>
  boundary_notice: string
}

export interface RenewalBadge {
  has_terms: boolean
  expiry_date?: string
  notice_status?: string | null
  intent?: string | null
  decision_status?: string | null
  outcome?: string | null
}
