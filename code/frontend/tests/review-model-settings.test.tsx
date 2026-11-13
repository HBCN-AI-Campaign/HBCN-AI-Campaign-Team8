import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import ReviewModelSettings from '@/views/settings/ReviewModelSettings'
const io = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn(), success: vi.fn() }))
vi.mock('@/api', () => ({ http: io }))
vi.mock('antd', () => { const components = {
  Alert: ({ message, action }: any) => <div role="alert">{message}{action}</div>,
  Button: ({ children, loading, type, ...props }: any) => <button {...props}>{children}</button>,
  Space: ({ children }: any) => <div>{children}</div>,
  Select: ({ options, onChange, loading, ...props }: any) => <select {...props} onChange={e => onChange(e.target.value)}>
    {options?.map((item: any) => <option key={item.value} value={item.value}>{item.label}</option>)}
  </select>,
  message: { success: io.success },
}; return { ...components, default: components } })
const models = [{ id: 'deepseek-v4.1-flash', label: 'DeepSeek' }, { id: 'glm-5.3', label: 'GLM' }]
afterEach(() => { cleanup(); vi.resetAllMocks() })
it('loads current selection, saves user choice, and does not launch a review', async () => {
  io.get.mockResolvedValue({ data: { model: models[0].id, models } })
  io.put.mockResolvedValue({ data: { model: models[1].id, models } })
  render(<ReviewModelSettings />)
  const selector = await screen.findByRole('combobox', { name: '审核模型' })
  await waitFor(() => expect((selector as HTMLSelectElement).value).toBe(models[0].id))
  fireEvent.change(selector, { target: { value: models[1].id } })
  fireEvent.click(screen.getByRole('button', { name: '保存模型选择' }))
  await waitFor(() => expect(io.put).toHaveBeenCalledWith('/api/settings/review-model', { model: 'glm-5.3' }))
  await waitFor(() => expect(io.success).toHaveBeenCalled())
  expect(io.put).toHaveBeenCalledTimes(1)
})
it('reads the actual model after a lost save response without repeating the write', async () => {
  io.get.mockResolvedValueOnce({ data: { model: models[0].id, models } })
    .mockResolvedValueOnce({ data: { model: models[1].id, models } })
  io.put.mockRejectedValue(new Error('offline'))
  render(<ReviewModelSettings />)
  await waitFor(() => expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe(models[0].id))
  fireEvent.change(screen.getByRole('combobox'), { target: { value: models[1].id } })
  fireEvent.click(screen.getByRole('button', { name: '保存模型选择' }))
  expect(await screen.findByRole('alert')).toHaveProperty('textContent', '保存响应未确认，已重新读取当前模型，请核对。重新读取')
  expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe(models[1].id)
  expect(screen.getByRole('button', { name: '保存模型选择' })).toHaveProperty('disabled', true)
  expect(io.get).toHaveBeenCalledTimes(2)
  expect(io.put).toHaveBeenCalledTimes(1)
  expect(io.success).not.toHaveBeenCalled()
})

it('allows a read retry when neither the save nor the current setting can be confirmed', async () => {
  io.get.mockResolvedValueOnce({ data: { model: models[0].id, models } })
    .mockRejectedValueOnce(new Error('read offline'))
    .mockResolvedValueOnce({ data: { model: models[1].id, models } })
  io.put.mockRejectedValue(new Error('response lost'))
  render(<ReviewModelSettings />)
  await waitFor(() => expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe(models[0].id))
  fireEvent.change(screen.getByRole('combobox'), { target: { value: models[1].id } })
  fireEvent.click(screen.getByRole('button', { name: '保存模型选择' }))
  expect(await screen.findByRole('alert')).toHaveProperty('textContent', '保存响应未确认，当前模型读取失败，请重试读取。重新读取')
  fireEvent.click(screen.getByRole('button', { name: '重新读取' }))
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe(models[1].id)
  expect(io.get).toHaveBeenCalledTimes(3)
  expect(io.put).toHaveBeenCalledTimes(1)
  expect(io.success).not.toHaveBeenCalled()
})

it('does not overwrite a saved model with a late initial StrictMode read', async () => {
  let finishFirst!: (value: unknown) => void
  io.get.mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve }))
    .mockResolvedValueOnce({ data: { model: models[0].id, models } })
  io.put.mockResolvedValue({ data: { model: models[1].id, models } })
  const { StrictMode } = await import('react')
  render(<StrictMode><ReviewModelSettings /></StrictMode>)
  await waitFor(() => expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe(models[0].id))
  fireEvent.change(screen.getByRole('combobox'), { target: { value: models[1].id } })
  fireEvent.click(screen.getByRole('button', { name: '保存模型选择' }))
  await waitFor(() => expect(io.success).toHaveBeenCalledTimes(1))
  const { act } = await import('@testing-library/react')
  await act(async () => { finishFirst({ data: { model: models[0].id, models } }) })
  expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe(models[1].id)
  expect(screen.getByRole('button', { name: '保存模型选择' })).toHaveProperty('disabled', true)
  expect(io.put).toHaveBeenCalledTimes(1)
})
