// Edit setup & re-plan keeps the restored song path and settings, and does
// not touch the finished pipeline. No browser and no live Maestro.
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const os = require('node:os')
const root = path.resolve(__dirname, '../..')
const esbuild = require(path.join(root, 'ui/node_modules/esbuild'))

const memory = new Map()
global.localStorage = {
  getItem: key => (memory.has(key) ? memory.get(key) : null),
  setItem: (key, value) => memory.set(key, String(value)),
  removeItem: key => memory.delete(key),
}
global.window = global

const requests = []
global.fetch = async (url, init = {}) => {
  const target = String(url)
  const method = init.method || 'GET'
  let body
  if (init.body) {
    body = JSON.parse(String(init.body))
  }
  requests.push({ url: target, method, body })
  if (method === 'DELETE') {
    throw new Error('re-plan must not delete a finished pipeline: ' + target)
  }
  if (target.includes('/upload')) {
    throw new Error('re-plan must not upload the empty placeholder file: ' + target)
  }
  if (target.includes('/director/pipeline/start')) {
    return { ok: true, json: async () => ({ pipeline_id: 'new-run' }) }
  }
  return {
    ok: true,
    json: async () => ({
      fps: 24,
      frames_minimum: 5,
      frames_steps: 4,
      frames_maximum: 241,
      default_num_inference_steps: 8,
    }),
  }
}

;(async () => {
  const bundle = await esbuild.build({
    stdin: {
      contents: [
        "import { useStore } from './src/stores/useStore';",
        "import { directorCanEditSetupAndReplan, directorSetupIsLocked } from './src/lib/directorReplan';",
        'global.store = useStore;',
        'global.canReplan = directorCanEditSetupAndReplan;',
        'global.setupLocked = directorSetupIsLocked;',
      ].join('\n'),
      resolveDir: path.join(root, 'ui'),
      loader: 'ts',
    },
    bundle: true,
    write: false,
    format: 'cjs',
    platform: 'browser',
    define: { 'process.env.NODE_ENV': '"development"' },
    logLevel: 'silent',
  })
  const file = path.join(os.tmpdir(), 'director-replan-bundle.cjs')
  fs.writeFileSync(file, bundle.outputFiles[0].text)
  require(file)

  const idle = {
    directorLoading: false,
    isGenerating: false,
    queueRunning: false,
    pipelineId: 'done-1',
    directorSourcePipelineId: 'done-1',
  }
  assert.equal(global.canReplan({
    ...idle,
    directorStep: 'review_video',
    pipelineStatus: { status: 'completed' },
  }), true, 'a finished review screen can re-plan')
  assert.equal(global.canReplan({
    ...idle,
    directorStep: 'review_video',
    pipelineStatus: { status: 'running' },
  }), false, 'an active render hides the button')
  assert.equal(global.canReplan({
    ...idle,
    directorStep: 'review_video',
    pipelineStatus: { status: 'completed' },
    isGenerating: true,
  }), false, 'another running render hides the button')
  assert.equal(global.canReplan({
    ...idle,
    directorStep: 'review_video',
    pipelineStatus: { status: 'completed' },
    queueRunning: true,
  }), false, 'a running queue hides the button')
  assert.equal(global.canReplan({
    directorStep: 'review_video',
    pipelineStatus: null,
    pipelineId: null,
    directorSourcePipelineId: 'saved-1',
    directorLoading: false,
    isGenerating: false,
    queueRunning: false,
  }), true, 'Open & Edit can re-plan before a new run starts')
  assert.equal(global.canReplan({
    directorStep: 'review_video',
    pipelineStatus: null,
    pipelineId: null,
    directorSourcePipelineId: null,
    directorLoading: false,
    isGenerating: false,
    queueRunning: false,
  }), false, 'the first prompt review, before any project exists, does not offer re-plan')
  assert.equal(global.setupLocked('style'), false, 'the setup form is editable on the description step')
  assert.equal(global.setupLocked('plan'), true)
  assert.equal(global.setupLocked('review_video'), false)

  const song = '/outputs/workspaces/demo/song.wav'
  const reference = '/outputs/workspaces/demo/reference.png'
  global.store.setState({
    directorSkill: 'music_video',
    directorStep: 'review_video',
    directorSceneDescription: 'A singer on a wet street.',
    directorAudioPath: song,
    directorAudioFile: new File([], 'demo.wav', { type: 'audio/wav' }),
    directorAnalysis: {
      duration: 12,
      sample_rate: 44100,
      bpm: 96,
      beats: [],
      downbeats: [],
      sections: [],
      onset_envelope: [],
      lyrics: [{ start: 0, end: 2, text: 'follow the light' }],
      vocals_path: null,
    },
    directorPlannedClips: [{ start: 0, end: 12, section_label: 'verse', energy: 0.4, suggested_prompt_hint: '', beat_count: 8, duration_frames: 288 }],
    directorClipPlans: [{ image_prompt: 'old image', video_prompt: 'old video' }],
    directorClipImages: [{ clipIndex: 0, prompt: 'old image', file: new File([], 'shot.png'), filename: 'shot.png' }],
    directorReferenceImagePath: reference,
    directorReferenceImage: new File([], 'reference.png', { type: 'image/png' }),
    directorCharacterRefPaths: ['/outputs/hero.png'],
    directorCharacterRefs: [new File([], 'hero.png', { type: 'image/png' })],
    directorCharacterRefLabels: ['hero'],
    directorLocationRefPaths: ['/outputs/street.png'],
    directorLocationRefs: [new File([], 'street.png', { type: 'image/png' })],
    directorLocationRefLabels: ['street'],
    directorH3References: [],
    directorResolution: '480p',
    directorAspectRatio: '9:16',
    directorSeamless: false,
    directorShotImageGuidance: 'generate',
    directorReviewShotPrompts: true,
    directorMusicClipSeconds: 6,
    directorAutoMode: true,
    directorH3TurboModeByModel: { minimax_h3_ref2va: true },
    directorH3SolModeByModel: { minimax_h3_ref2va: false },
    selectedModelPerMode: { video: 'ltx2_22B_distilled_1_1', image: 'flux2_klein_9b' },
    savedLoraPerMode: { video: { activated_loras: ['Film.safetensors'], loras_multipliers: '0.8' } },
    directorSourcePipelineId: 'done-1',
    directorProjectId: 'project-1',
    pipelineId: 'done-1',
    pipelineStatus: { id: 'done-1', status: 'completed', phase: 'completed', auto_mode: true, progress: { current: 1, total: 1, message: 'Done', step: 0, total_steps: 0 }, clip_plans: [], clip_images: [], output_files: ['final.mp4'], error: null, pause_reason: null, llm_streaming: false },
    pipelinePolling: false,
    models: [],
    servicesConfig: { use_director_v2: true },
  })

  global.store.getState().directorReviseBrief()
  const revised = global.store.getState()
  assert.equal(revised.directorStep, 'style')
  assert.equal(revised.directorClipPlans.length, 0)
  assert.equal(revised.directorClipImages.length, 0)
  assert.equal(revised.pipelineId, null)
  assert.equal(revised.pipelineStatus, null)
  assert.equal(revised.directorAudioPath, song, 'the saved song path is kept')
  assert.equal(revised.directorAudioFile.size, 0, 'the restored file is still the empty placeholder')
  assert.equal(revised.directorSceneDescription, 'A singer on a wet street.')
  assert.equal(revised.directorAnalysis.bpm, 96)
  assert.equal(revised.directorReferenceImagePath, reference)
  assert.deepEqual(revised.directorCharacterRefLabels, ['hero'])
  assert.deepEqual(revised.directorLocationRefPaths, ['/outputs/street.png'])
  assert.equal(revised.directorResolution, '480p')
  assert.equal(revised.directorAspectRatio, '9:16')
  assert.equal(revised.directorSeamless, false)
  assert.equal(revised.directorShotImageGuidance, 'generate')
  assert.equal(revised.directorReviewShotPrompts, true)
  assert.equal(revised.directorMusicClipSeconds, 6)
  assert.equal(revised.directorH3TurboModeByModel.minimax_h3_ref2va, true)
  assert.equal(revised.selectedModelPerMode.image, 'flux2_klein_9b')
  assert.equal(revised.savedLoraPerMode.video.loras_multipliers, '0.8')
  assert.equal(revised.directorSourcePipelineId, 'done-1', 'the finished run stays the parent of the next revision')
  assert.equal(revised.directorProjectId, 'project-1')
  assert.equal(global.setupLocked(revised.directorStep), false)

  await revised.startDirectorPipeline('now')
  const started = requests.find(request => request.url.includes('/director/pipeline/start'))
  assert.ok(started, 'Generate starts a new pipeline')
  assert.equal(started.body.audio_path, song)
  assert.equal(started.body.reference_image_path, reference)
  assert.equal(started.body.scene_description, 'A singer on a wet street.')
  assert.equal(started.body.prepared_clip_plans, undefined, 'the old shot plan is not reused')
  assert.equal(started.body.director_resolution_preset, '480p')
  assert.equal(started.body.director_aspect_ratio, '9:16')
  assert.equal(started.body.seamless, false)
  assert.equal(started.body.shot_image_guidance, 'generate')
  assert.equal(started.body.review_shot_prompts, true)
  assert.equal(started.body.director_music_clip_seconds, 6)
  assert.equal(started.body.image_model, 'flux2_klein_9b')
  assert.equal(started.body.director_ui_snapshot.directorH3TurboModeByModel.minimax_h3_ref2va, true)
  assert.equal(started.body._director_parent_pipeline_id, 'done-1')
  assert.equal(started.body._director_project_id, 'project-1')
  assert.ok(!requests.some(request => request.method === 'DELETE'))
  assert.ok(!requests.some(request => request.url.includes('/upload')))
  console.log('Director re-plan: visibility, unlocked setup, saved song path and untouched gallery passed')
  process.exit(0)
})().catch(error => {
  console.error(error)
  process.exitCode = 1
})
