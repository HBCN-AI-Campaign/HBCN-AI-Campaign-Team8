import { ModelsDev } from '@opencode/core/models-dev'
import { LayerNode } from '@opencode/util/effect/layer-node'
import { Effect } from 'effect'

export const APPROVED_MODELS = ["deepseek-v4.1-flash", "glm-5.3", "qwen3.8-flash"]

// Read the installed SDK's provider catalog. Do not replace model capabilities
// with a project output cap or silently fall back to the SDK's 32k default.
// The bundled snapshot/cache works offline; no model/provider request is made.
const catalog = await Effect.runPromise(Effect.gen(function* () {
  const service = yield* ModelsDev.Service
  return yield* service.get()
}).pipe(Effect.provide(LayerNode.compile(ModelsDev.configured({ fetch: false })))))
const models = catalog.find(provider => provider.info.id === 'alibaba-cn')?.models

export function providerModels(modelID: string) {
  if (!APPROVED_MODELS.includes(modelID)) throw new Error("Unapproved runtime model")
  return Object.fromEntries(APPROVED_MODELS.map(id => {
    const model = models?.find(model => model.id === id)
    if (!model?.limit.context || !model.limit.output) throw new Error(`SDK model capabilities missing: ${id}`)
    return [id, { name: id, limit: { ...model.limit } }]
  }))
}
