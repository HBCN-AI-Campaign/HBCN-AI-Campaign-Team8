import { Alert, Collapse } from 'antd'
import type { SourceCoverage, SourceReferences } from './api'

export default function Coverage({ summary, manifest }: { summary?: SourceCoverage; manifest?: SourceReferences }) {
  const observed = summary?.observed
  const count = observed ? Object.values(observed).reduce((a, b) => a + (b || 0), 0) : 0
  return <>
    {(!summary || summary.inspection === 'not_recorded') && <p>这版资料未记录附件/外链清单，不能据此声称整套内容已读全。</p>}
    {summary?.inspection === 'partial' && <Alert type="warning" message="附件/外链登记未完成，清单可能不全；请对照原件。" />}
    {observed && <p>覆盖登记：内嵌文件/对象 {observed.embedded_file || 0}；外链 {observed.link || 0}；正文附件字样 {observed.text_mention || 0}；未展开动作 {observed.unexpanded_object || 0}。这些是观察次数，不能证明附件齐全或缺失。</p>}
    {(count > 0 || Boolean(manifest?.entries.length)) && <Alert type="info" message="附件/链接登记不等于已读正文。本轮仅使用实际解析片段，未自动展开附件或访问链接。" />}
    {manifest?.entries.length ? <Collapse size="small" items={[{ key: 'references', label: '查看附件与链接登记', children: <ul>{manifest.entries.map((entry, index) => <li key={index}>
      {entry.kind === 'embedded_file' ? '文件/对象' : entry.kind === 'link' ? '链接' : entry.kind === 'text_mention' ? '正文提及' : '未展开动作'} · {entry.location}
      {entry.label ? ` · ${entry.label}` : ''}{entry.target_hint ? ` · ${entry.target_hint}` : ''} · 未由此读取目标正文
    </li>)}</ul> }]} /> : null}
  </>
}
