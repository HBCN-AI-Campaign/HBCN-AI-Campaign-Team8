/** Friendly names for the two existing collaboration accounts; IDs and permissions stay server-owned. */
export const expertAccounts = [
  { name: '审核专家甲', shortName: '专家甲', username: 'qa_collaborator_20261031', previousName: '验收专用·协作参与者' },
  { name: '审核专家乙', shortName: '专家乙', username: 'qa_uninvited_20261031', previousName: '验收专用·未邀请者' },
]

export function accountDisplayName(name: string): string {
  return expertAccounts.find(account => account.previousName === name || account.shortName === name)?.name || name
}

export function expertAccountForLogin(value: string) {
  const name = value.trim()
  return expertAccounts.find(account => account.name === name || account.shortName === name || account.username === name)
}

export function loginUsername(value: string): string {
  const name = value.trim()
  return expertAccountForLogin(name)?.username || (
    name === '初审人' || name === '经办人' ? 'maker'
    : name === '复核人' || name === '审核人' ? 'checker'
    : name)
}
