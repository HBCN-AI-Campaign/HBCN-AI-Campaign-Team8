import { useEffect, useMemo, useRef, useState } from 'react'
import axios from 'axios'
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
  Table,
  Tag,
  Empty,
  Space,
  type TableColumnsType,
} from 'antd'
import { DownloadOutlined, PlusOutlined, SearchOutlined, ReloadOutlined } from '@ant-design/icons'
import type { Dayjs } from 'dayjs'
import { api, apiErrorMessage } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { TaskOut, ParseRunSummary } from '@/types'
import { fmt, statusText, statusType } from '@/utils'
import UploadRunsPanel from '@/components/UploadRunsPanel'
import { uploadExecutionState } from '@/parsing/progress'
import { downloadFilteredTaskList } from '@/supportingExport'
import { isGuaranteeSet } from '@/review-config/types'

// ---- 搜索条件下拉（底层状态值，label 在组件内按角色渲染）----
const STATUS_VALUES = ['pending', 'ai_reviewing', 'to_recheck', 'completed']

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

export default function DashboardView() {
  const navigate = useNavigate()
  const { message, modal } = App.useApp()
  const role = useAuthStore((s) => s.role)
  const token = useAuthStore((s) => s.token)
  const userId = useAuthStore((s) => s.userId)
  const mounted = useRef(false)
  const isOperator = role === 'operator'

  const [snapshot, setSnapshot] = useState<{ token: string; tasks: TaskOut[]; runs: ParseRunSummary[] }>({ token, tasks: [], runs: [] })
  const tasks = snapshot.token === token ? snapshot.tasks : []
  const taskCodes = new Set(tasks.map(task => task.task_code))
  const runs = snapshot.token === token ? snapshot.runs.filter(run => !run.task_code || !taskCodes.has(run.task_code)
    || uploadExecutionState(run) !== 'completed') : []
  const [business, setBusiness] = useState<'all' | 'loan' | 'guarantee'>('all')
  const businessTasks = tasks.filter(task => business === 'all'
    || isGuaranteeSet(task.rule_set_id, task.review_kind) === (business === 'guarantee'))
  const [moreFilters, setMoreFilters] = useState(false)
  const [search, setSearch] = useState<SearchState>(EMPTY_SEARCH)
  const [appliedSearch, setAppliedSearch] = useState<SearchState>(EMPTY_SEARCH)
  const [loading, setLoading] = useState(true)
  const [runsLoading, setRunsLoading] = useState(true)
  const [loadError, setLoadError] = useState(false)
  const [runsError, setRunsError] = useState(false)
  const [resuming, setResuming] = useState('')
  const continueRequest = useRef<{ token: string; id: string } | null>(null)
  const [continueError, setContinueError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])

  useEffect(() => {
    continueRequest.current = null
    setResuming('')
    setContinueError('')
  }, [token])

  const tabCount = (status: string) => businessTasks.filter(task => task.status === status).length

  // 单条任务是否命中搜索条件
  const matchSearch = (x: TaskOut): boolean => {
    if (appliedSearch.loanContract && !(x.loan_contract_numbers ?? []).some(
      (number) => number.toLowerCase().includes(appliedSearch.loanContract.trim().toLowerCase()),
    )) return false
    if (appliedSearch.status && x.status !== appliedSearch.status) return false
    if (appliedSearch.borrower) {
      const k = appliedSearch.borrower.toLowerCase()
      const inBorrower = (x.borrower ?? '').toLowerCase().includes(k)
      const inCustName = [x.customer_name, x.customer_name_zh, x.customer_name_en].some(name => name?.toLowerCase().includes(k))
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
    () => businessTasks.filter(matchSearch),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tasks, appliedSearch, business],
  )
  const hasFilters = !!(business !== 'all' || appliedSearch.status || appliedSearch.customerNo
    || appliedSearch.borrower || appliedSearch.taskCode || appliedSearch.loanContract || appliedSearch.dateRange)

  const goTask = (code: string) => navigate(`/tasks/${encodeURIComponent(code)}`)
  const deleteTask = (row: TaskOut) => {
    const requestToken = token
    modal.confirm({
      title: `删除任务 ${row.task_code}？`,
      content: '删除后将从任务列表移除，历史记录保留。正在处理的任务须等待处理结束。',
      okText: '删除', cancelText: '取消', okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await api.deleteTask(row.task_code)
          if (!mounted.current || useAuthStore.getState().token !== requestToken) return
          setSnapshot(current => current.token === requestToken ? { ...current,
            tasks: current.tasks.filter(task => task.task_code !== row.task_code),
            runs: current.runs.filter(run => run.task_code !== row.task_code) } : current)
          message.success('任务已删除')
        } catch (error) {
          if (mounted.current && useAuthStore.getState().token === requestToken) message.error(apiErrorMessage(error, '删除失败，请重试'))
          throw error
        }
      },
    })
  }
  const resetSearch = () => {
    setBusiness('all')
    setSearch(EMPTY_SEARCH)
    setAppliedSearch(EMPTY_SEARCH)
  }

  useEffect(() => {
    let active = true
    let timer: number | undefined
    let tasksActive = false
    let runsActive = false
    let taskFailure: PromiseRejectedResult | null = null
    let runFailure: PromiseRejectedResult | null = null
    setLoading(true)
    setRunsLoading(true)
    setSnapshot({ token, tasks: [], runs: [] })
    setLoadError(false)
    setRunsError(false)
    const load = async (silent = false) => {
      const isCurrent = () => active && useAuthStore.getState().token === token
      const [taskResult, runResult] = await Promise.allSettled([
        (async () => {
          try {
            if (taskFailure) throw taskFailure.reason
            const rows = silent ? await api.listTasks(isOperator, undefined, { silent: true }) : await api.listTasks(isOperator)
            if (!Array.isArray(rows)) throw new Error('任务列表响应格式不正确')
            if (isCurrent()) {
              setSnapshot(previous => ({ ...previous, token, tasks: rows }))
              setLoadError(false)
            }
            return rows
          } catch (error) {
            if (isCurrent()) setLoadError(true)
            throw error
          } finally {
            if (isCurrent()) setLoading(false)
          }
        })(),
        (async () => {
          try {
            if (runFailure) throw runFailure.reason
            const rows = silent ? await api.listParseRuns({ silent: true }) : await api.listParseRuns()
            if (!Array.isArray(rows)) throw new Error('上传处理记录响应格式不正确')
            if (isCurrent()) {
              setSnapshot(previous => ({ ...previous, token, runs: rows }))
              setRunsError(false)
            }
            return rows
          } catch (error) {
            if (isCurrent()) setRunsError(true)
            throw error
          } finally {
            if (isCurrent()) setRunsLoading(false)
          }
        })(),
      ])
      if (!active || useAuthStore.getState().token !== token) return
      const taskRows = taskResult.status === 'fulfilled' && Array.isArray(taskResult.value) ? taskResult.value : null
      const runRows = runResult.status === 'fulfilled' && Array.isArray(runResult.value) ? runResult.value : null
      // A failed read does not mean the last observed background work has stopped.
      const terminalFailure = (result: PromiseSettledResult<unknown>) => {
        if (result.status !== 'rejected' || !axios.isAxiosError(result.reason)) return false
        const status = result.reason.response?.status
        return status != null && status >= 400 && status < 500 && ![408, 429].includes(status)
      }
      if (taskRows) tasksActive = taskRows.some(task => task.execution
        ? task.execution.recovery_pending || ['queued', 'running'].includes(task.execution.status)
        : task.status === 'ai_reviewing')
      else if (taskResult.status === 'rejected' && terminalFailure(taskResult)) {
        tasksActive = false
        taskFailure = taskResult
      }
      if (runRows) runsActive = runRows.some(run => (run.task_execution ?? run.execution)?.recovery_pending
        || ['queued', 'running'].includes(uploadExecutionState(run)))
      else if (runResult.status === 'rejected' && terminalFailure(runResult)) {
        runsActive = false
        runFailure = runResult
      }
      if (tasksActive || runsActive) timer = window.setTimeout(() => void load(true), 5000)
    }
    void load()
    return () => { active = false; window.clearTimeout(timer) }
  }, [token, isOperator, refreshKey])

  const continueUpload = async (id: string) => {
    if (!mounted.current || useAuthStore.getState().token !== token
      || continueRequest.current?.token === token) return
    const request = { token, id }
    continueRequest.current = request
    setResuming(id)
    setContinueError('')
    try {
      const resumed = await api.continueParseTask(id)
      if (!mounted.current || useAuthStore.getState().token !== token || continueRequest.current !== request) return
      if (resumed.task_code) goTask(resumed.task_code)
      else message.success('已提交继续保存请求，请查看服务端处理状态')
      setRefreshKey(value => value + 1)
    } catch (error) {
      if (mounted.current && useAuthStore.getState().token === token && continueRequest.current === request) {
        setContinueError(`${apiErrorMessage(error)} 请先刷新处理记录核对结果，避免重复提交。`)
      }
    } finally {
      if (continueRequest.current === request) {
        continueRequest.current = null
        if (mounted.current && useAuthStore.getState().token === token) setResuming('')
      }
    }
  }

  const columns: TableColumnsType<TaskOut> = [
    { title: '任务编号', dataIndex: 'task_code', width: 130 },
    { title: '业务类别', width: 120, render: (_, row) => <Tag>{isGuaranteeSet(row.rule_set_id, row.review_kind)
      ? row.rule_set_id === 'guarantee_corporate' ? '公司担保' : row.rule_set_id === 'guarantee_personal' ? '个人担保' : '担保'
      : '贷款'}</Tag> },
    ...(business === 'guarantee' ? [] : [{ title: '贷款合同', width: 180, render: (_: unknown, row: TaskOut) =>
      isGuaranteeSet(row.rule_set_id, row.review_kind) ? '—' : row.loan_contract_numbers?.join('、') || '未提取到合同号' }]),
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
    { title: business === 'loan' ? '借款人（客户名）' : '客户名称', width: 180,
      render: (_, row) => isGuaranteeSet(row.rule_set_id, row.review_kind)
        ? row.customer_name_zh || row.customer_name_en || row.customer_name || '—'
        : row.borrower || <span style={{ color: 'var(--muted)' }}>待核实</span> },
    ...(business === 'guarantee' ? [] : [{
      title: '提款金额', width: 170,
      render: (_: unknown, row: TaskOut) => isGuaranteeSet(row.rule_set_id, row.review_kind) ? '—'
        : row.drawdown_amount == null ? <span style={{ color: 'var(--muted)' }}>待核实</span>
          : `${row.drawdown_currency ? `${row.drawdown_currency} ` : ''}${fmt(row.drawdown_amount)}`,
    }]),
    {
      title: '提交时间',
      width: 160,
      render: (_, row) => <span style={{ color: 'var(--muted)' }}>{fmtDate(row.created_at)}</span>,
    },
    {
      title: '状态（节点）',
      width: 120,
      render: (_, row) => {
        const execution = row.execution
        if (row.status === 'ai_reviewing' && execution && ['review', 'refresh'].includes(execution.stage)) {
          if (execution.recovery_pending) return <Tag color="processing">等待恢复审核</Tag>
          if (execution.status === 'completed') return <Tag color="warning">审核已结束，待处理</Tag>
          if (execution.status === 'failed') return <Tag color="error">审核执行失败</Tag>
          if (execution.status === 'interrupted') return <Tag color="warning">审核执行已中断</Tag>
        }
        return <Tag color={statusType(row.status)}>{statusText(row.status, role)}</Tag>
      },
    },
    {
      title: '操作',
      width: 190,
      render: (_, row) => (
        <Space size={4}>
          {row.submitted_by === userId
            && (row.status === 'pending' || row.status === 'ai_reviewing') && (
            <Button
              type="link"
              style={{ color: 'var(--amber)', padding: 0 }}
              onClick={(e) => {
                e.stopPropagation()
                navigate(`/tasks/${encodeURIComponent(row.task_code)}?tab=final`)
              }}
            >
              补件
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
          {isOperator && row.submitted_by === userId && <Button type="link" danger
            style={{ padding: 0 }} onClick={event => { event.stopPropagation(); deleteTask(row) }}>删除</Button>}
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
        <Space wrap>
          <Button icon={<DownloadOutlined />} disabled={loading || loadError || !filteredTasks.length}
            title="导出当前筛选的全部任务行（跨分页），不包含材料明细或原件"
            onClick={() => downloadFilteredTaskList(filteredTasks)}>导出清单</Button>
          <Button icon={<ReloadOutlined />} loading={loading || runsLoading} onClick={() => setRefreshKey(value => value + 1)}>刷新任务</Button>
          {isOperator && <Button type="primary" icon={<PlusOutlined />} onClick={() => navigate(business === 'guarantee' ? '/create?business=guarantee' : '/create')}>发起审核</Button>}
        </Space>
      </div>

      <Space wrap role="group" aria-label="业务筛选" style={{ marginBottom: 16 }}>
        {(['all', 'loan', 'guarantee'] as const).map(value => <Button key={value}
          type={business === value ? 'primary' : 'default'} aria-pressed={business === value}
          onClick={() => {
            setBusiness(value)
            if (value === 'guarantee') {
              setSearch(current => ({ ...current, loanContract: '' }))
              setAppliedSearch(current => ({ ...current, loanContract: '' }))
            }
          }}>{value === 'all' ? '全部业务' : value === 'loan' ? '贷款' : '担保'}</Button>)}
      </Space>
      <div className="todo-overview" aria-label="流程数量总览">
        {[
          { value: 'pending', label: '待处理' },
          { value: 'ai_reviewing', label: '智能审核中' },
          { value: 'to_recheck', label: '待复核' },
          { value: 'completed', label: '已完成' },
        ].map((item) => (
          <button key={item.value} type="button"
            className={`todo-stat${appliedSearch.status === item.value ? ' active' : ''}`}
            aria-pressed={appliedSearch.status === item.value} onClick={() => {
              const status = appliedSearch.status === item.value ? '' : item.value
              setSearch(current => ({ ...current, status }))
              setAppliedSearch(current => ({ ...current, status }))
            }}>
            <Statistic title={item.label} value={loading || loadError ? '—' : tabCount(item.value)} suffix="件" />
          </button>
        ))}
      </div>
      {loadError && <Alert type="error" showIcon message="任务列表加载失败"
        description="暂时无法取得任务数据，请重试。" style={{ marginBottom: 12 }}
        action={<Button size="small" onClick={() => setRefreshKey(value => value + 1)}>重新加载</Button>} />}
      {continueError && <Alert type="warning" showIcon closable onClose={() => setContinueError('')}
        message="继续处理请求未取得正常回执" description={continueError} style={{ marginBottom: 12 }}
        action={<Button size="small" loading={runsLoading} onClick={() => setRefreshKey(value => value + 1)}>刷新处理记录</Button>} />}
      {(runs.length > 0 || runsLoading || runsError) && <details className="dashboard-processing">
        <summary>材料处理进度 · {runsLoading && !runs.length ? '正在读取' : `${runs.length} 项`}
          {runs.some(run => ['queued', 'running'].includes(uploadExecutionState(run))) && <span> · {runs.filter(run => ['queued', 'running'].includes(uploadExecutionState(run))).length} 项处理中</span>}
          {runsError && <span className="dashboard-processing-error"> · 读取失败，请展开重试</span>}
          {runs.some(run => ['failed', 'interrupted'].includes(uploadExecutionState(run))) &&
            <span className="dashboard-processing-error"> · 有失败或中断，请查看</span>}
        </summary>
        <UploadRunsPanel runs={runs} isOperator={isOperator} loading={runsLoading} failed={runsError}
          resuming={resuming} onRefresh={() => setRefreshKey(value => value + 1)}
          onContinue={id => void continueUpload(id)} onOpen={goTask}
          onInspect={id => navigate(`/create?run=${encodeURIComponent(id)}`)} />
      </details>}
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
              placeholder="客户名称"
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
          {business !== 'guarantee' && (moreFilters || !!search.loanContract) && <Form.Item label="贷款合同" tooltip="仅检索授信函中实际提取的合同号" style={{ marginBottom: 12 }}>
            <Input value={search.loanContract} placeholder="贷款合同号" allowClear style={{ width: 220 }}
              onChange={(e) => setSearch((s) => ({ ...s, loanContract: e.target.value }))} />
          </Form.Item>}
          {(moreFilters || !!search.dateRange) && <Form.Item label="提交时间" style={{ marginBottom: 12 }}>
            <DatePicker.RangePicker
              value={search.dateRange}
              style={{ width: 240 }}
              placeholder={['开始日期', '结束日期']}
              onChange={(v) => setSearch((s) => ({ ...s, dateRange: v as [Dayjs, Dayjs] | null }))}
            />
          </Form.Item>}
          <Form.Item style={{ marginBottom: 12, marginInlineEnd: 0 }}>
            <Space>
              <Button type="primary" htmlType="submit" icon={<SearchOutlined />}>
                查询
              </Button>
              <Button icon={<ReloadOutlined />} onClick={resetSearch}>
                重置
              </Button>
              <Button type="link" onClick={() => setMoreFilters(value => !value)}>{moreFilters ? '收起筛选' : '更多筛选'}</Button>
            </Space>
          </Form.Item>
        </Form>
      </Card>

      {/* 任务列表 */}
      <Card
        className="todo-list-card"
        style={{ marginTop: 16 }}
        title={
          <span>
            任务列表
            <Tag style={{ marginLeft: 8 }}>{loading || loadError ? '—' : `共 ${filteredTasks.length} 条`}</Tag>
          </span>
        }
      >
        <Table<TaskOut>
          loading={loading}
          scroll={{ x: 1200 }}
          rowKey="task_code"
          dataSource={loadError ? [] : filteredTasks}
          columns={columns}
          pagination={{ defaultPageSize: 10, hideOnSinglePage: true, showSizeChanger: true,
            showTotal: total => `共 ${total} 条任务` }}
          onRow={(row) => ({
            onClick: () => goTask(row.task_code),
            style: { cursor: 'pointer' },
          })}
          locale={{ emptyText: loading ? '正在加载任务…' : loadError ? '任务数据暂不可用' : (
            <Empty description={hasFilters ? '没有符合筛选条件的任务'
              : runs.length ? '暂无可显示的审核任务，请查看上方材料处理记录' : runsLoading ? '正在核对上传处理记录，请稍候'
                : runsError ? '上传状态待确认，请先刷新处理记录' : isOperator ? '暂无审核任务'
                  : '暂无可查看的审核任务，待经办人提交后可在此查看'}>
              {hasFilters ? <Button onClick={resetSearch}>清除全部筛选</Button>
                : !runs.length && !runsError && !runsLoading && isOperator ? <Button type="primary" onClick={() => navigate('/create')}>发起第一笔审核</Button>
                  : isOperator && <span className="muted">提交材料后，任务会显示在这里。</span>}
            </Empty>
          ) }}
        />
      </Card>
    </div>
  )
}
