import { onScopeDispose, reactive } from 'vue'
import { analysisChoice, modelKey, rememberAnalysis, translationKinds } from './book.js'

// Reader instances are keyed by route. Persist only the pair of public IDs.
export function useTranslationModels(work) {
  const choices = reactive({})
  function sync({ key }) {
    for (const kind of translationKinds) {
      if (key == null || key === modelKey(work, kind)) choices[kind] = analysisChoice(work, kind) ?? null
    }
  }
  sync({ key: null })
  window.addEventListener('storage', sync)
  onScopeDispose(() => window.removeEventListener('storage', sync))

  function selectModel(kind, choice) {
    choices[kind] = choice
    rememberAnalysis(work, choice, kind)
  }
  return { choices, selectModel }
}
