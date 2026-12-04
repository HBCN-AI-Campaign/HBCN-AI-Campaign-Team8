/** Friendly names for the two existing collaboration accounts; IDs and permissions stay server-owned. */
export const expertAccounts = [
  { name: '审核专家甲', shortName: '专家甲', username: 'qa_collaborator_20261031', previousName: '验收专用·协作参与者' },
  { name: '审核专家乙', shortName: '专家乙', username: 'qa_uninvited_20261031', previousName: '验收专用·未邀请者' },
]

export function accountDisplayName(name: string, role?: string): string {
  if (/team[\s_-]*9|第[九9]组/i.test(name)) {
    if (role === 'operator') return '经办人'
    if (role === 'reviewer') return '复核人'
    if (/maker|经办|初审/i.test(name)) return '经办人'
    if (/checker|复核|审核/i.test(name)) return '复核人'
  }
  return expertAccounts.find(account => account.previousName === name || account.shortName === name)?.name || name
}

export function expertAccountForLogin(value: string) {
  const name = value.trim()
  return expertAccounts.find(account => account.name === name || account.shortName === name || account.username === name)
}

export function loginUsername(value: string, roles: { maker?: string; checker?: string } = {}): string {
  const name = value.trim()
  return expertAccountForLogin(name)?.username || (
    name === '初审人' || name === '经办人' || name.toLowerCase() === 'maker' ? roles.maker || 'maker'
    : name === '复核人' || name === '审核人' || name.toLowerCase() === 'checker' ? roles.checker || 'checker'
    : name)
}
