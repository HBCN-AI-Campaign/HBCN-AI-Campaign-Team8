// Context source: @opencode/sdk 2.0.32's bundled models.dev snapshot,
// @opencode/core/dist/chunks/instance-ec8g0tcf.js:
// alibaba-cn.models["deepseek-v4.1-flash"].limit.context = 1_000_000.
// Output stays at this project's existing 32_000 request cap, not the catalog's 384_000.
export const APPROVED_MODELS = ["deepseek-v4.1-flash", "glm-5.3"]

export function providerModels(modelID: string) {
  if (!APPROVED_MODELS.includes(modelID)) throw new Error("Unapproved runtime model")
  // Both entries have a 1M context in the bundled alibaba-cn catalog. Keep
  // the existing output cap; GLM is selected only for an explicit review run.
  return Object.fromEntries(APPROVED_MODELS.map(id => [id,
    { name: id, limit: { context: 1_000_000, output: 32_000 } },
  ]))
}
