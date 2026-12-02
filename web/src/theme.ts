/** 主题定义与切换：深色工程台（B）/ 白暖调纸感（B 备选）。
 *  AntD token 决定组件皮肤；data-theme 决定 CSS 变量（含滚动条）。localStorage 记忆。 */
import type { ThemeConfig } from 'antd'

export type ThemeName = 'dark' | 'light'
const KEY = 'ragbase-theme'

export function getStoredTheme(): ThemeName {
  const v = localStorage.getItem(KEY)
  return v === 'dark' ? 'dark' : 'light' // M9-UI1：默认纸感浅色（基准主题）
}

export function applyTheme(name: ThemeName): void {
  document.documentElement.setAttribute('data-theme', name)
  localStorage.setItem(KEY, name)
}

const darkTheme: ThemeConfig = {
  token: {
    colorPrimary: '#7c83ff',
    colorInfo: '#7c83ff',
    colorBgLayout: '#0e0f13',
    colorBgContainer: '#16171d',
    colorBgElevated: '#1b1d26',
    colorBorder: '#262833',
    colorBorderSecondary: '#1f2129',
    borderRadius: 6,
    colorText: '#e8e9ee',
    colorTextSecondary: '#9297ad',
    colorTextTertiary: '#8a93a3',
    colorTextLightSolid: '#ffffff', // Tooltip 白字（深底）；主按钮文字单独用 Button.primaryColor
    colorTextPlaceholder: '#8a93a3',
    colorError: '#e5696f',
    colorLink: '#a5abff',
  },
  components: {
    Button: { primaryColor: '#0e0f13' }, // 靛蓝钮上深字 ~5:1（不影响 Tooltip 白字）
    Layout: { siderBg: '#101118', headerBg: 'transparent', bodyBg: '#0e0f13' },
    Menu: {
      itemBg: 'transparent',
      itemSelectedBg: 'rgba(124, 131, 255, 0.12)',
      itemSelectedColor: '#c3c8ff',
      itemColor: '#9297ad',
      itemHoverColor: '#e8e9ee',
    },
    Table: { headerBg: '#12131a' }, // colorBgContainer 必须实色——'transparent' 会使派生背景算成 #000
    Drawer: { colorBgElevated: '#12131a' },
    Modal: { colorBgElevated: '#12131a' },
  },
}

const lightTheme: ThemeConfig = {
  token: {
    colorPrimary: '#5b62e8',
    colorInfo: '#5b62e8',
    colorBgLayout: '#fbfaf7',
    colorBgContainer: '#ffffff',
    colorBgElevated: '#ffffff',
    colorBorder: '#e8e4da',
    colorBorderSecondary: '#efeae0',
    borderRadius: 8,
    colorText: '#2b2a26',
    colorTextSecondary: '#8a8578',
    colorTextTertiary: '#6f6659',
    colorTextLightSolid: '#ffffff',
    colorTextPlaceholder: '#a29a8a',
    colorError: '#d93025',
    colorLink: '#5b62e8',
  },
  components: {
    Button: { primaryColor: '#ffffff' }, // 靛蓝钮白字
    Layout: { siderBg: '#f3efe8', headerBg: 'transparent', bodyBg: '#fbfaf7' },
    Menu: {
      itemBg: 'transparent',
      itemSelectedBg: 'rgba(91, 98, 232, 0.12)',
      itemSelectedColor: '#5b62e8',
      itemColor: '#8a8578',
      itemHoverColor: '#2b2a26',
    },
    Table: { headerBg: '#f6f4ee' },
    Drawer: { colorBgElevated: '#ffffff' },
    Modal: { colorBgElevated: '#ffffff' },
  },
}

export function antdTheme(name: ThemeName): ThemeConfig {
  return name === 'light' ? lightTheme : darkTheme
}
