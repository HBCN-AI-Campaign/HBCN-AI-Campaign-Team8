import { useEffect } from 'react'
import { RouterProvider } from 'react-router-dom'
import { ConfigProvider, App as AntdApp, type ThemeConfig } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { router } from '@/router'
import { bindNavigate, bindMessage } from '@/api'
import './feedback.css'

// 将 api 拦截器的导航回调绑定到 router 实例（替代 Vue 的 router.push）
bindNavigate((path) => router.navigate(path))

const theme: ThemeConfig = {
  token: {
    colorPrimary: '#db0011',
    colorLink: '#333333', colorLinkHover: '#333333', colorLinkActive: '#202020',
    colorInfo: '#666666', colorInfoBg: '#fafafa', colorInfoBorder: '#d7d8d6',
    colorText: '#333333', colorTextSecondary: '#666666', colorBorder: '#d7d8d6',
    colorBgLayout: '#f5f5f5', colorSuccess: '#276449', colorWarning: '#8c5d0a', colorError: '#b42318',
    fontFamily: '"Helvetica Neue", Helvetica, Arial, "PingFang SC", "Microsoft YaHei", sans-serif',
    fontSize: 13, fontSizeSM: 12, fontSizeLG: 14, fontSizeHeading1: 22, fontSizeHeading2: 18, fontSizeHeading3: 14, borderRadius: 0, controlHeight: 36, controlHeightLG: 40, controlHeightSM: 28,
    padding: 16, paddingLG: 24, paddingSM: 12,
    borderRadiusLG: 0, borderRadiusSM: 0, fontWeightStrong: 500,
  },
  components: {
    Layout: { headerHeight: 64 },
    Table: { headerBg: '#f5f5f5', headerColor: '#666666', headerSplitColor: 'transparent', headerBorderRadius: 0, rowHoverBg: '#fafafa', cellPaddingBlock: 12, cellFontSize: 13, cellFontSizeMD: 13, cellFontSizeSM: 13 },
    Tabs: { inkBarColor: '#db0011', itemSelectedColor: '#333333', itemHoverColor: '#333333', itemActiveColor: '#333333', titleFontSize: 13, horizontalMargin: '0', horizontalItemGutter: 24, horizontalItemPadding: '12px 0' },
    Button: { fontWeight: 400, contentFontSize: 13, contentFontSizeLG: 14, contentFontSizeSM: 12, primaryShadow: 'none', defaultShadow: 'none', dangerShadow: 'none', defaultHoverColor: '#333333', defaultHoverBorderColor: '#333333', defaultHoverBg: '#fafafa', defaultActiveColor: '#333333', defaultActiveBorderColor: '#333333', defaultActiveBg: '#f5f5f5' },
    Form: { labelFontSize: 13, itemMarginBottom: 20, verticalLabelPadding: '0 0 6px' },
    Input: { hoverBorderColor: '#666666', activeBorderColor: '#333333', activeShadow: '0 0 0 2px rgba(51, 51, 51, 0.25)' },
    InputNumber: { hoverBorderColor: '#666666', activeBorderColor: '#333333', activeShadow: '0 0 0 2px rgba(51, 51, 51, 0.25)' },
    Select: { optionHeight: 32, hoverBorderColor: '#666666', activeBorderColor: '#333333', activeOutlineColor: 'rgba(51, 51, 51, 0.25)', optionSelectedBg: '#f5f5f5', optionSelectedFontWeight: 500 },
    Modal: { titleFontSize: 20 },
  },
}

/** 内层组件：拿到 antd App 的 message 实例并注入给 api 拦截器 */
function Bootstrap() {
  const { message } = AntdApp.useApp()
  useEffect(() => {
    bindMessage(message)
  }, [message])
  return <RouterProvider router={router} />
}

export default function App() {
  return (
    <ConfigProvider locale={zhCN} theme={theme}>
      <AntdApp message={{ top: 72, maxCount: 3 }}>
        <Bootstrap />
      </AntdApp>
    </ConfigProvider>
  )
}
