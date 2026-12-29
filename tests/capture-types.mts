// Compile with tsc --noEmit --strict --target es2022 --module nodenext tests/capture-types.mts
import { Ranked, type RankedPayload } from '../ranked.mjs'

const options = {
  requestId: 'capture-123', rankedLicense: 'ranked-data-v1', sourceIds: [], costBasis: 'included',
} as const

const result: Promise<RankedPayload> = new Ranked('Pipeline').capture(async (models, tools) => {
  const input: string = await tools.index('document')
  const response = await models.chat(input, 4)
  if (false) {
    // @ts-expect-error The instrumented callback must preserve the input types.
    await models.chat(3, 4)
    // @ts-expect-error Unregistered tools are not available.
    await tools.another()
    // @ts-expect-error The provider result keeps its shape.
    response.missing
  }
  return { count: response.count }
}, {
  ...options,
  models: { chat: ['vendor', 'chat-v1', async (text: string, limit: number) => ({
    count: Math.min(text.length, limit), usage: { input_tokens: 2, output_tokens: 1 },
  })] },
  tools: { index: ['index', (text: string) => text.toUpperCase(), true] },
})
void result

new Ranked('Pipeline').capture(async (models, tools) => {
  if (false) {
    // @ts-expect-error No model bindings were provided.
    await models.chat()
  }
  return { count: await tools.count('abc') }
}, { ...options, model: 'Parser', tools: { count: ['counter', (s: string) => s.length, true] } })
