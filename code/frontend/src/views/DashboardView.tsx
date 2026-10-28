import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Alert,
  App,
  Statistic,
  Button,
  Card,
  Form,
  Select,
  Input,
  DatePicker,
  Radio,
  Table,
  Tag,
  Empty,
  Space,
  type TableColumnsType,
} from 'antd'
import { PlusOutlined, SearchOutlined, ReloadOutlined } from '@ant-design/icons'
import type { Dayjs } from 'dayjs'
import { api } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { TaskOut, ParseRunSummary } from '@/types'
import { fmt, statusText, statusType } from '@/utils'
import UploadRunsPanel from '@/components/UploadRunsPanel'

// ---- 搜索条件下拉（底层状态值，label 在组件内按角色渲染）----
const STATUS_VALUES = ['pending', 'ai_reviewing', 'to_recheck', 'need_supplement', 'completed']

interface SearchState {
  status: string
  customerNo: string
  borrower: string
  taskCode: string
  loanContract: string
  dateRange: [Dayjs, Dayjs] | null
}

const EMPTY_SEARCH: SearchState = {
  status: '',
  customerNo: '',
  borrower: '',
  taskCode: '',
  loanContract: '',
  dateRange: null,
}

// created_at → YYYY-MM-DD（用于日期区间比较）
function dateKey(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}
function fmtDate(iso?: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

function matchTab(status: string, t: string): boolean {
  if (t === 'all') return true
  // 经办人「进行中」= 待处理 + 智能审核中 + 待复核
  if (t === 'progress')
    return status === 'pending' || status === 'ai_reviewing' || status === 'to_recheck'
  return status === t
}

export default function DashboardView() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const role = useAuthStore((s) => s.role)
  const token = useAuthStore((s) => s.token)
  const mounted = useRef(false)
  const isOperator = role === 'operator'

  const [snapshot, setSnapshot] = useState<{ token: string; tasks: TaskOut[]; runs: ParseRunSummary[] }>({ token, tasks: [], runs: [] })
  const tasks = snapshot.token === token ? snapshot.tasks : []
  const taskCodes = new Set(tasks.map(task => task.task_code))
  const runs = snapshot.token === token ? snapshot.runs.filter(run => !run.task_code || !taskCodes.has(run.task_code)) : []
  const [tab, setTab] = useState('all')
  const [search, setSearch] = useState<SearchState>(EMPTY_SEARCH)
  const [appliedSearch, setAppliedSearch] = useState<SearchState>(EMPTY_SEARCH)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [runsError, setRunsError] = useState(false)
  const [resuming, setResuming] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  // 列表右上角状态 tab（经办人 / 审核人 视角不同）
  const tabs = isOperator
    ? [
        { value: 'all', label: '所有任务' },
        { value: 'progress', label: '进行中' },
        { value: 'need_supplement', label: '待我补件' },
        { value: 'completed', label: '已完成' },
      ]
    : [
        { value: 'all', label: '全部' },
        { value: 'pending', label: '待处理' },
        { value: 'ai_reviewing', label: '智能审核中' },
        { value: 'to_recheck', label: '待复核' },
        { value: 'need_supplement', label: '退回待补件' },
        { value: 'completed', label: '已完成' },
      ]

  const tabCount = (t: string) => tasks.filter((x) => matchTab(x.status, t)).length

  // 单条任务是否命中搜索条件
  const matchSearch = (x: TaskOut): boolean => {
    if (appliedSearch.loanContract && !(x.loan_contract_numbers ?? []).some(
      (number) => number.toLowerCase().includes(appliedSearch.loanContract.trim().toLowerCase()),
    )) return false
    if (appliedSearch.status && x.status !== appliedSearch.status) return false
    if (appliedSearch.borrower) {
      const k = appliedSearch.borrower.toLowerCase()
      const inBorrower = (x.borrower ?? '').toLowerCase().includes(k)
      const inCustName = (x.customer_name ?? '').toLowerCase().includes(k)
      if (!inBorrower && !inCustName) return false
    }
    if (appliedSearch.taskCode && !x.task_code.toLowerCase().includes(appliedSearch.taskCode.toLowerCase()))
      return false
    if (appliedSearch.customerNo) {
      const k = appliedSearch.customerNo.toLowerCase()
      if (!(x.customer_no ?? '').toLowerCase().includes(k)) return false
    }
    if (appliedSearch.dateRange && appliedSearch.dateRange[0] && appliedSearch.dateRange[1]) {
      const dk = dateKey(x.created_at)
      const start = appliedSearch.dateRange[0].format('YYYY-MM-DD')
      const end = appliedSearch.dateRange[1].format('YYYY-MM-DD')
      if (!dk || dk < start || dk > end) return false
    }
    return true
  }

  // 列表 = 状态 tab + 搜索条件 叠加
  const filteredTasks = useMemo(
    () => tasks.filter((x) => matchTab(x.status, tab) && matchSearch(x)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tasks, tab, appliedSearch],
  )
  const hasFilters = tab !== 'all' || !!(appliedSearch.status || appliedSearch.customerNo
    || appliedSearch.borrower || appliedSearch.taskCode || appliedSearch.loanContract || appliedSearch.dateRange)

  const goTask = (code: string) => navigate(`/tasks/${encodeURIComponent(code)}`)
  const resetSearch = () => {
    setSearch(EMPTY_SEARCH)
    setAppliedSearch(EMPTY_SEARCH)
    setTab('all')
  }

  useEffect(() => {
    let active = true
    let timer: number | undefined
    setLoading(true)
    setSnapshot({ token, tasks: [], runs: [] })
    setLoadError(false)
    setRunsError(false)
    setResuming('')
    const load = async () => {
      const [taskResult, runResult] = await Promise.allSettled([api.listTasks(isOperator), api.listParseRuns()])
      if (!active || useAuthStore.getState().token !== token) return
      const taskRows = taskResult.status === 'fulfilled' && Array.isArray(taskResult.value) ? taskResult.value : null
      const runRows = runResult.status === 'fulfilled' && Array.isArray(runResult.value) ? runResult.value : null
      setSnapshot(previous => ({ token,
        tasks: taskRows ?? previous.tasks,
        runs: runRows ?? previous.runs,
      }))
      setLoadError(taskRows === null)
      setRunsError(runRows === null)
      setLoading(false)
      const taskCodes = new Set(taskRows?.map(task => task.task_code))
      const hasWork = taskRows?.some(task => task.status === 'ai_reviewing') || runRows?.some(run =>
        run.task_code ? !taskCodes.has(run.task_code)
          : run.state === 'running' || run.state === 'queued' || run.task_state === 'running' || run.task_state === 'queued'
            || (run.create_task && run.state === 'completed' && !run.task_state))
      if (hasWork) timer = window.setTimeout(() => void load(), 5000)
    }
    void load()
    return () => { active = false; window.clearTimeout(timer) }
  }, [token, isOperator, refreshKey])

  const continueUpload = async (id: string) => {
    if (resuming) return
    setResuming(id)
    try {
      const resumed = await api.continueParseTask(id)
      if (!mounted.current || useAuthStore.getState().token !== token) return
      if (resumed.task_code) goTask(resumed.task_code)
      else message.success('后台继续保存本批解析结果，无需重新上传')
      setRefreshKey(value => value + 1)
    } catch {
      if (mounted.current && useAuthStore.getState().token === token) message.error('未能继续保存，请刷新处理记录后重试')
    } finally {
      if (mounted.current && useAuthStore.getState().token === token) setResuming('')
    }
  }

  const columns: TableColumnsType<TaskOut> = [
    { title: '任务编号', dataIndex: 'task_code', width: 130 },
    { title: '贷款合同', width: 180, render: (_, row) => row.loan_contract_numbers?.join('、') || '未提取到合同号' },
    {
      title: '客户号',
      dataIndex: 'customer_no',
      width: 110,
      render: (_, row) =>
        row.customer_no ? (
          <Tag>{row.customer_no}</Tag>
        ) : (
          <span style={{ color: 'var(--muted)' }}>—</span>
        ),
    },
    { title: '借款人（客户名）', dataIndex: 'borrower', width: 180,
      render: (_, row) =>
        row.borrower ? row.borrower : <span style={{ color: 'var(--muted)' }}>待核实</span> },
    {
      title: '金额',
      width: 170,
      // 金额未识别到时是 null：给用户看"待核实"，不要露出 null，也不要当成 0
      render: (_, row) =>
        row.drawdown_amount == null ? (
          <span style={{ color: 'var(--muted)' }}>待核实</span>
        ) : (
          `${row.drawdown_currency ? `${row.drawdown_currency} ` : ''}${fmt(row.drawdown_amount)}`
        ),
    },
    {
      title: '提交时间',
      width: 160,
      render: (_, row) => <span style={{ color: 'var(--muted)' }}>{fmtDate(row.created_at)}</span>,
    },
    {
      title: '状态（节点）',
      width: 120,
      render: (_, row) => <Tag color={statusType(row.status)}>{statusText(row.status, role)}</Tag>,
    },
    {
      title: '操作',
      width: 150,
      render: (_, row) => (
        <Space size={4}>
          {isOperator && row.status === 'need_supplement' && (
            <Button
              type="link"
              style={{ color: 'var(--amber)', padding: 0 }}
              onClick={(e) => {
                e.stopPropagation()
                navigate(`/tasks/${encodeURIComponent(row.task_code)}?tab=final`)
              }}
            >
              去补件
            </Button>
          )}
          <Button
            type="link"
            style={{ padding: 0 }}
            onClick={(e) => {
              e.stopPropagation()
              goTask(row.task_code)
            }}
          >
            查看详情
          </Button>
        </Space>
      ),
    },
  ]

  return (
    <div>
      <div className="dashboard-heading">
        <div>
          <h2>我的待办</h2>
          <p className="muted">查看任务进度，继续处理审核与补件事项。</p>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} loading={loading} onClick={() => setRefreshKey(value => value + 1)}>刷新任务</Button>
          {isOperator && <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate('/create')}>发起审核</Button>}
        </Space>
      </div>

      <div className="todo-overview" aria-label="流程数量总览">
        {[
          { value: 'pending', label: '待处理' },
          { value: 'ai_reviewing', label: '智能审核中' },
          { value: 'to_recheck', label: '待复核' },
          { value: 'completed', label: '已完成' },
        ].map((item) => (
          <button key={item.value} type="button"
            className={`todo-stat${tab === item.value ? ' active' : ''}`}
            aria-pressed={tab === item.value} onClick={() => setTab(item.value)}>
            <Statistic title={item.label} value={loading || loadError ? '—' : tabCount(item.value)} suffix="件" />
          </button>
        ))}
      </div>
      <p className="muted">数量仅统计已保存的审核任务；上传解析进度在下方单独显示。退回待补件 {loading || loadError ? '—' : tabCount('need_supplement')} 件。</p>
      {loadError && <Alert type="error" showIcon message="任务列表加载失败"
        description="暂时无法取得任务数据，请重试。" style={{ marginBottom: 12 }}
        action={<Button size="small" onClick={() => setRefreshKey(value => value + 1)}>重新加载</Button>} />}
      <UploadRunsPanel runs={runs} isOperator={isOperator} loading={loading} failed={runsError}
        resuming={resuming} onRefresh={() => setRefreshKey(value => value + 1)}
        onContinue={id => void continueUpload(id)} onOpen={goTask}
        onInspect={id => navigate(`/create?run=${encodeURIComponent(id)}`)} />
      {/* 搜索 / 筛选栏 */}
      <Card size="small" styles={{ body: { padding: '16px 16px 4px' } }}>
        <Form layout="inline" style={{ rowGap: 12 }} onFinish={() => setAppliedSearch(search)}>
          <Form.Item label="节点/状态" style={{ marginBottom: 12 }}>
            <Select
              value={search.status || undefined}
              placeholder="全部节点"
              allowClear
              style={{ width: 150 }}
              options={STATUS_VALUES.map((v) => ({ value: v, label: statusText(v, role) }))}
              onChange={(v) => setSearch((s) => ({ ...s, status: v || '' }))}
            />
          </Form.Item>
          <Form.Item label="客户号" style={{ marginBottom: 12 }}>
            <Input
              value={search.customerNo}
              placeholder="客户号"
              allowClear
              style={{ width: 140 }}
              onChange={(e) => setSearch((s) => ({ ...s, customerNo: e.target.value }))}
            />
          </Form.Item>
          <Form.Item label="客户名" style={{ marginBottom: 12 }}>
            <Input
              value={search.borrower}
              placeholder="借款人/客户名称"
              allowClear
              style={{ width: 180 }}
              onChange={(e) => setSearch((s) => ({ ...s, borrower: e.target.value }))}
            />
          </Form.Item>
          <Form.Item label="任务编号" style={{ marginBottom: 12 }}>
            <Input
              value={search.taskCode}
              placeholder="任务编号"
              allowClear
              style={{ width: 180 }}
              onChange={(e) => setSearch((s) => ({ ...s, taskCode: e.target.value }))}
            />
          </Form.Item>
          <Form.Item label="贷款合同" style={{ marginBottom: 12 }}>
            <Input value={search.loanContract} placeholder="贷款合同号" allowClear style={{ width: 220 }}
              onChange={(e) => setSearch((s) => ({ ...s, loanContract: e.target.value }))} />
          </Form.Item>
          <Form.Item label="提交时间" style={{ marginBottom: 12 }}>
            <DatePicker.RangePicker
              value={search.dateRange}
              style={{ width: 240 }}
              placeholder={['开始日期', '结束日期']}
              onChange={(v) => setSearch((s) => ({ ...s, dateRange: v as [Dayjs, Dayjs] | null }))}
            />
          </Form.Item>
          <Form.Item style={{ marginBottom: 12, marginInlineEnd: 0 }}>
            <Space>
              <Button type="primary" htmlType="submit" icon={<SearchOutlined />}>
                查询
              </Button>
              <Button icon={<ReloadOutlined />} onClick={resetSearch}>
                重置
              </Button>
            </Space>
          </Form.Item>
        </Form>
        <p className="muted">贷款合同仅检索授信函中实际提取的合同号；未提取到合同号的任务不会命中此条件。</p>
      </Card>

      {/* 任务列表 */}
      <Card
        className="todo-list-card"
        style={{ marginTop: 16 }}
        title={
          <span>
            我的待办
            <Tag style={{ marginLeft: 8 }}>{loading || loadError ? '—' : `共 ${filteredTasks.length} 条`}</Tag>
          </span>
        }
        extra={
          <Radio.Group
            size="small"
            value={tab}
            onChange={(e) => setTab(e.target.value)}
            optionType="button"
          >
            {tabs.map((t) => (
              <Radio.Button key={t.value} value={t.value}>
                {t.label}（{loading || loadError ? '—' : tabCount(t.value)}）
              </Radio.Button>
            ))}
          </Radio.Group>
        }
      >
        <Table<TaskOut>
          loading={loading}
          scroll={{ x: 1200 }}
          rowKey="task_code"
          dataSource={filteredTasks}
          columns={columns}
          pagination={{ defaultPageSize: 10, hideOnSinglePage: true, showSizeChanger: true,
            showTotal: total => `共 ${total} 条任务` }}
          onRow={(row) => ({
            onClick: () => goTask(row.task_code),
            style: { cursor: 'pointer' },
          })}
          locale={{ emptyText: loading ? '正在加载任务…' : loadError ? '任务数据暂不可用' : (
            <Empty description={hasFilters ? '没有符合筛选条件的任务'
              : runs.length ? '材料处理中，任务保存后将在此显示' : runsError ? '上传状态待确认，请先刷新处理记录' : '暂无审核任务'}>
              {hasFilters ? <Button onClick={resetSearch}>清除全部筛选</Button>
                : isOperator && !runs.length && !runsError ? <Button type="primary" onClick={() => navigate('/create')}>发起第一笔审核</Button>
                  : <span className="muted">经办人提交材料后，任务会显示在这里。</span>}
            </Empty>
          ) }}
        />
      </Card>
    </div>
  )
}
