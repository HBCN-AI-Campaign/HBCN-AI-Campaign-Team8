// User-requested presentation profiles. These have no user IDs and never enter invitation APIs or AI context.
export const expertShowcase = [
  {
    key: 'credit', name: '审核专家丙', avatarSeed: 0,
    specialty: '授信审核 · 额度与提款条件',
    bio: '关注授信额度、贷款期限、担保条件及提款前提，梳理授信批复与贷款合同的对应关系。适合讨论额度占用、条件落实和条款差异。',
    tags: ['授信额度', '提款条件', '担保条款'],
  },
  {
    key: 'payment', name: '审核专家丁', avatarSeed: 1,
    specialty: '资金结算 · 贷款支付安排',
    bio: '关注收款人、付款路径和资金用途，核对支付指令与合同约定。适合讨论受托支付、自主支付及资金流向需要补充哪些依据。',
    tags: ['贷款支付', '资金用途', '收款人'],
  },
  {
    key: 'finance', name: '审核专家戊', avatarSeed: 2,
    specialty: '财务分析 · 融资需求核对',
    bio: '核对财务报表、交易金额及融资需求，关注报表期间、币种和数据之间的对应关系。适合讨论金额差异和还款来源的材料支持。',
    tags: ['财务报表', '融资需求', '还款来源'],
  },
  {
    key: 'settlement', name: '审核专家己', avatarSeed: 3,
    specialty: '国际结算 · 运输与交付条款',
    bio: '关注贸易术语、运输安排、交付节点与单据日期，梳理合同和运输单据之间的对应关系。适合讨论分批交付、单据日期差异和履约证明。',
    tags: ['国际结算', '贸易术语', '运输单据'],
  },
]
