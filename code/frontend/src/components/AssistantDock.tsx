import { Suspense, lazy, useEffect, useRef, useState } from 'react'
import { Drawer, FloatButton, Spin, Tooltip } from 'antd'
import { ExpandOutlined, RobotOutlined } from '@ant-design/icons'
import { useLocation, useNavigate } from 'react-router-dom'
import { useAuthStore } from '@/stores/auth'
import './AssistantDock.css'

// 复用现有的全屏助手界面：抽屉只是换了个容器装它，AssistantView 本身零改动。
const AssistantView = lazy(() => import('@/views/AssistantView'))

// FAB 尺寸、拖拽判定阈值、与视口的安全边距；吸附到左/右边缘时留的缝。
const FAB_SIZE = 52
const DRAG_THRESHOLD = 6
const MARGIN = 16
const STORAGE_KEY = 'assistant-dock-fab-pos'

interface FabPos {
  top: number
  /** 吸附边：决定用 left 还是 right 贴边 */
  edge: 'left' | 'right'
}

/** 读取上次保存的位置；无记录则默认右下角。 */
function loadPos(): FabPos {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as FabPos
      if (typeof parsed.top === 'number' && (parsed.edge === 'left' || parsed.edge === 'right')) return parsed
    }
  } catch {
    /* 存储不可用时忽略 */
  }
  return { top: window.innerHeight - FAB_SIZE - 32, edge: 'right' }
}

/** 把 top 夹在视口安全区内，避免拖出屏幕。 */
function clampTop(top: number): number {
  const max = window.innerHeight - FAB_SIZE - MARGIN
  return Math.min(Math.max(top, MARGIN), Math.max(MARGIN, max))
}

/**
 * 悬浮式「慧眼助手」：可拖拽的常驻触发按钮 + 右侧滑出抽屉。
 *
 * 设计取舍：助手信息密度高（会话列表、消息流、输入框、工具箱、协作面板），
 * 气泡/小浮窗放不下，因此采用右侧抽屉——看单据在左、问助手在右，互不遮挡。
 * 全屏路由 /assistant 仍保留，抽屉右上角提供「全屏打开」入口。
 *
 * FAB 支持拖拽：按住拖动改变位置，松手吸附到最近的左/右边缘并记忆到 localStorage；
 * 拖动位移小于阈值才视为点击（打开抽屉），避免误触。
 *
 * 仅对 reviewer 角色显示，与顶栏「慧眼助手」按钮的可见范围一致。
 */
export default function AssistantDock() {
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState<FabPos>(loadPos)
  const [dragging, setDragging] = useState(false)
  const role = useAuthStore((state) => state.role)
  const navigate = useNavigate()
  const isAssistantPage = useLocation().pathname === '/assistant'

  // 拖拽过程中的瞬时状态放 ref，避免频繁 setState 丢帧。
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const dragState = useRef<{ startX: number; startY: number; left: number; top: number; moved: boolean } | null>(null)
  const [livePos, setLivePos] = useState<{ left: number; top: number } | null>(null)
  // 用 ref 镜像最新 pos / livePos，供原生事件回调读取（避免闭包过期）。
  const posRef = useRef(pos)
  const livePosRef = useRef(livePos)
  posRef.current = pos
  livePosRef.current = livePos

  // 视口尺寸变化时，重新夹取 top 并保持吸附边，防止 FAB 跑到屏幕外。
  useEffect(() => {
    const onResize = () => setPos((prev) => ({ ...prev, top: clampTop(prev.top) }))
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  /*
   * 用原生 DOM 事件（而非 React 合成事件）实现拖拽：
   * Ant Design FloatButton 内部可能拦截/改写 pointer 事件，React 合成事件不可靠。
   * pointermove/up 常驻绑在 window，靠 dragState 是否存在来判断是否正在拖拽，
   * 避免「按下后立刻松手」时 up 监听还没注册而丢失点击。
   */
  useEffect(() => {
    const wrap = wrapRef.current
    if (!wrap) return

    const onMove = (event: PointerEvent) => {
      const state = dragState.current
      if (!state) return
      const dx = event.clientX - state.startX
      const dy = event.clientY - state.startY
      if (!state.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD) return
      state.moved = true
      setDragging(true)
      const left = Math.min(Math.max(state.left + dx, MARGIN), window.innerWidth - FAB_SIZE - MARGIN)
      const top = clampTop(state.top + dy)
      setLivePos({ left, top })
    }

    const onUp = () => {
      const state = dragState.current
      if (!state) return
      dragState.current = null
      if (!state.moved) {
        // 未越过阈值 → 点击，打开抽屉
        setDragging(false)
        setOpen(true)
        return
      }
      // 吸附到最近的左/右边缘并记忆
      const current = livePosRef.current ?? { left: state.left, top: state.top }
      const edge: 'left' | 'right' = current.left + FAB_SIZE / 2 < window.innerWidth / 2 ? 'left' : 'right'
      const next: FabPos = { top: clampTop(current.top), edge }
      setPos(next)
      setLivePos(null)
      setDragging(false)
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(next)) } catch { /* 忽略存储失败 */ }
    }

    const onDown = (event: PointerEvent) => {
      if (event.button !== 0) return
      event.preventDefault()
      const current = posRef.current
      const left = current.edge === 'right' ? window.innerWidth - FAB_SIZE - MARGIN : MARGIN
      dragState.current = { startX: event.clientX, startY: event.clientY, left, top: current.top, moved: false }
    }

    wrap.addEventListener('pointerdown', onDown)
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    return () => {
      wrap.removeEventListener('pointerdown', onDown)
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
  }, [])

  // 非审核人员不显示；已经在全屏助手页时也不必再浮一个入口。
  if (role !== 'reviewer' || isAssistantPage) return null

  const openFullscreen = () => {
    setOpen(false)
    navigate('/assistant')
  }

  // 拖拽中用绝对像素定位；静止时用吸附边（left/right）定位，便于响应式。
  const dragStyle: React.CSSProperties = livePos
    ? { left: livePos.left, top: livePos.top, right: 'auto', bottom: 'auto' }
    : pos.edge === 'right'
      ? { right: MARGIN, top: pos.top, left: 'auto', bottom: 'auto' }
      : { left: MARGIN, top: pos.top, right: 'auto', bottom: 'auto' }

  return (
    <>
      <div
        ref={wrapRef}
        className={`assistant-dock-fab-wrap${dragging ? ' is-dragging' : ''}`}
        style={dragStyle}
      >
        <Tooltip title={dragging ? '' : '慧眼助手（可拖拽）'} placement={pos.edge === 'right' ? 'left' : 'right'}>
          <FloatButton
            className="assistant-dock-fab"
            type="primary"
            icon={<RobotOutlined />}
            aria-label="打开慧眼助手，可拖拽移动"
          />
        </Tooltip>
      </div>
      <Drawer
        className="assistant-dock-drawer"
        placement="right"
        open={open}
        onClose={() => setOpen(false)}
        width="min(560px, 92vw)"
        title="慧眼助手"
        destroyOnClose={false}
        maskClosable
        extra={
          <Tooltip title="全屏打开">
            <ExpandOutlined className="assistant-dock-expand" role="button" aria-label="全屏打开慧眼助手" onClick={openFullscreen} />
          </Tooltip>
        }
        styles={{ body: { padding: 0, height: '100%', overflow: 'hidden' } }}
      >
        <Suspense fallback={<Spin tip="加载慧眼助手"><div style={{ minHeight: 200 }} /></Spin>}>
          <AssistantView />
        </Suspense>
      </Drawer>
    </>
  )
}
