/** When the finished Director project can return to setup and plan again. */

export interface DirectorReplanVisibility {
  directorStep: string
  pipelineStatus: { status?: string } | null
  pipelineId: string | null
  directorSourcePipelineId: string | null
  directorLoading: boolean
  isGenerating: boolean
  queueRunning: boolean
}

const SETUP_LOCK_AFTER = 'plan'

const DIRECTOR_STEPS = [
  'upload', 'analyze', 'structure', 'style', 'plan', 'review',
  'generate_images', 'plan_video', 'review_video',
] as const

/**
 * Setup stays editable through the description step, and again on the
 * finished review screen. It locks only while a plan is being written
 * or rendered.
 */
export function directorSetupIsLocked(step: string): boolean {
  const current = DIRECTOR_STEPS.indexOf(step as typeof DIRECTOR_STEPS[number])
  return current >= DIRECTOR_STEPS.indexOf(SETUP_LOCK_AFTER) && step !== 'review_video'
}

/**
 * Show "Edit setup & re-plan" after a completed run, and after Dashboard
 * Open & Edit (which clears the live pipeline but keeps the source id).
 * Hide it while this project, the queue, or another render is still working,
 * and hide it on the first prompt review before anything has been rendered.
 */
export function directorCanEditSetupAndReplan(input: DirectorReplanVisibility): boolean {
  if (input.directorStep !== 'review_video') return false
  if (input.directorLoading || input.isGenerating || input.queueRunning) return false
  const status = input.pipelineStatus?.status
  if (status && status !== 'completed' && status !== 'failed' && status !== 'cancelled') {
    return false
  }
  if (status === 'completed') return true
  return !input.pipelineId && Boolean(input.directorSourcePipelineId)
}
