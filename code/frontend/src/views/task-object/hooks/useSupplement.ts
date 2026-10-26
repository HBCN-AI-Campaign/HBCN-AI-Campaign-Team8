import { useCallback, useState } from 'react'
import type { MessageInstance } from 'antd/es/message/interface'
import type { UploadFile } from 'antd/es/upload/interface'
import { api } from '@/api'
import type { TaskDetail } from '@/types'

/**
 * 补件流程（经办人）：上传补件材料 + 后端 OCR + 整任务规则重跑。
 */
export function useSupplement(
  code: string,
  onDetailRefresh: (d: TaskDetail) => void,
  message: MessageInstance,
) {
  const [supping, setSupping] = useState(false)
  const [suppNote, setSuppNote] = useState('')
  const [suppFiles, setSuppFiles] = useState<File[]>([])
  const [suppFileList, setSuppFileList] = useState<UploadFile[]>([])

  const onSuppUploadChange = useCallback((info: { fileList: UploadFile[] }) => {
    setSuppFileList(info.fileList)
    setSuppFiles(info.fileList.map((f) => f.originFileObj as File).filter(Boolean))
  }, [])

  const doSupplement = useCallback(async () => {
    if (!suppFiles.length) {
      message.info('请先上传补件文件')
      return
    }
    setSupping(true)
    try {
      const fresh = await api.supplementTask(code, suppFiles, suppNote)
      onDetailRefresh(fresh)
      setSuppFiles([])
      setSuppFileList([])
      setSuppNote('')
      message.success('补件已上传并完成规则重新核对，任务已转回审核人处理')
    } catch {
      /* 拦截器已提示 */
    } finally {
      setSupping(false)
    }
  }, [code, suppFiles, suppNote, onDetailRefresh, message])

  return {
    supping,
    suppNote,
    setSuppNote,
    suppFiles,
    suppFileList,
    onSuppUploadChange,
    doSupplement,
  }
}
