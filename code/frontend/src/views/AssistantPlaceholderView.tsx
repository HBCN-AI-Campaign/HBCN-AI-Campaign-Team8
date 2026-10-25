import { Button, Card, Result, Space, Tag } from 'antd'
import { ArrowLeftOutlined } from '@ant-design/icons'
import { useNavigate, useParams } from 'react-router-dom'

export default function AssistantPlaceholderView() {
  const navigate = useNavigate()
  const { code = '', todoId = '' } = useParams<{ code: string; todoId: string }>()

  return (
    <Card variant="borderless">
      <Space direction="vertical" size="large" style={{ width: '100%' }}>
        <Button icon={<ArrowLeftOutlined />} onClick={() => navigate(`/tasks/${encodeURIComponent(code)}`)}>
          返回审核任务
        </Button>
        <Result
          status="info"
          title="智慧助手"
          subTitle="此页面用于后续承载需处理项的对话、理由说明与补充材料。"
          extra={(
            <Space wrap>
              <Tag color="processing">任务 {code}</Tag>
              <Tag color="warning">需处理项 {todoId}</Tag>
            </Space>
          )}
        />
      </Space>
    </Card>
  )
}
