import { createBrowserRouter, Navigate, useLocation } from 'react-router-dom'
import { appBase } from '@/deployment'
import { lazy, Suspense } from 'react'
import { Spin } from 'antd'
import MainLayout from '@/layouts/MainLayout'
import ProtectedRoute from '@/router/ProtectedRoute'
import LoginView from '@/views/LoginView'
import DashboardView from '@/views/DashboardView'
import CreateTaskView from '@/views/CreateTaskView'
import LightSessionBridge from '@/views/LightSessionBridge'
import TaskObjectView from '@/views/TaskObjectView'
import SettingsLayout from '@/views/settings/SettingsLayout'

const AssistantView = lazy(() => import('@/views/AssistantView'))
const RuleSettings = lazy(() => import('@/views/settings/RuleSettings'))
const ReviewModelSettings = lazy(() => import('@/views/settings/ReviewModelSettings'))
const GlossarySettings = lazy(() => import('@/views/settings/GlossarySettings'))

function CreateTaskRoute() {
  const { search } = useLocation()
  const runId = new URLSearchParams(search).get('run') ?? ''
  // A different recovery record starts a new page lifecycle, cancelling old reads.
  return <ProtectedRoute operatorOnly><CreateTaskView key={runId} /></ProtectedRoute>
}

// 页面导航元数据
export interface NavItem {
  path: string
  title: string
  icon: string
  operatorOnly?: boolean
}

export const navItems: NavItem[] = [
  { path: '/dashboard', title: '我的待办', icon: 'DataBoard' },
  { path: '/create', title: '发起审核任务', icon: 'Upload', operatorOnly: true },
  { path: '/assistant', title: '慧眼助手', icon: 'Robot' },
]

export const router = createBrowserRouter([
  { path: '/light-session', element: <LightSessionBridge /> },
  {
    path: '/login',
    element: <LoginView />,
  },
  {
    path: '/',
    element: (
      <ProtectedRoute>
        <MainLayout />
      </ProtectedRoute>
    ),
    children: [
      { index: true, element: <Navigate to="/dashboard" replace /> },
      { path: 'dashboard', element: <DashboardView /> },
      {
        path: 'create',
        element: <CreateTaskRoute />,
      },
      { path: 'tasks/:code', element: <TaskObjectView /> },
      { path: 'assistant', element: <ProtectedRoute><Suspense fallback={<Spin tip="加载慧眼助手"><div style={{ minHeight: 200 }} /></Spin>}><AssistantView /></Suspense></ProtectedRoute> },
      {
        path: 'settings',
        element: <SettingsLayout />,
        children: [
          { index: true, element: <Navigate to="rules" replace /> },
          { path: 'review-model', element: <Suspense fallback={<Spin />}><ReviewModelSettings /></Suspense> },
          { path: 'rules', element: <Suspense fallback={<Spin tip="加载规则维护"><div style={{ minHeight: 200 }} /></Spin>}><RuleSettings reviewBindingConnected /></Suspense> },
          { path: 'glossary', element: <Suspense fallback={<Spin tip="加载术语管理"><div style={{ minHeight: 200 }} /></Spin>}><GlossarySettings /></Suspense> },
        ],
      },
    ],
  },
  { path: '*', element: <Navigate to="/dashboard" replace /> },
], { basename: appBase })
