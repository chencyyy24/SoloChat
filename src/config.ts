/**
 * 项目地址与作者联系方式配置文件
 * 修改后执行 `npm run build`（本机版）或 `npm run build:sakura`（外网版）即可生效。
 */
export interface ProjectLink {
  /** 显示名称（内置词条自动多语言翻译，自定义文案原样显示） */
  label: string
  /** 完整链接地址（https:// 或 http://） */
  url: string
}

export interface ContactItem {
  /** 联系方式名称，如 '邮箱'、'GitHub'、'微信' 等 */
  label: string
  /** 展示及一键复制的内容 */
  value: string
  /** 可选跳转链接（如 mailto:... 或 https://...）；留空则仅展示复制按钮 */
  href?: string
}

export const siteConfig = {
  /** 「项目地址」子界面内容 */
  projectLinks: [
    {
      label: 'GitHub 仓库',
      url: 'https://github.com/your-username/SoloChat',
    },
  ] as ProjectLink[],

  /** 「联系作者」子界面内容 */
  contacts: [
    {
      label: '邮箱',
      value: 'author@example.com',
      href: 'mailto:author@example.com',
    },
    {
      label: 'GitHub',
      value: 'https://github.com/your-username',
      href: 'https://github.com/your-username',
    },
  ] as ContactItem[],
}
