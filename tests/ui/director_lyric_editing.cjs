// Exercise inline correction of Whisper lyric segments in the real Director UI.
// Network requests are intercepted; no settings or jobs are written to a
// running Maestro app.
const assert = require('node:assert/strict');
const path = require('node:path');
const root = path.resolve(__dirname, '../..');
const esbuild = require(path.join(root, 'ui/node_modules/esbuild'));
const playwright = require(process.env.MAESTRO_PLAYWRIGHT || 'playwright');

const lyrics = [
  {start: 0, end: 2.4, text: 'Follow the light home', speaker: 'speaker_1'},
  {start: 3.1, end: 5.2, text: 'Misheard second line', speaker: 'speaker_1'},
  {start: 6.0, end: 8.1, text: 'Third line', speaker: null},
];
const analysis = {
  duration: 10,
  sample_rate: 44100,
  bpm: 120,
  beats: [],
  downbeats: [],
  sections: [{start: 0, end: 10, label: 'verse', energy: 0.5}],
  onset_envelope: [],
  lyrics: lyrics.map(segment => ({...segment})),
  vocals_path: null,
  song_structure: [
    {label: 'intro', display_label: 'Intro', start: 0},
    {label: 'verse', display_label: 'Verse', start: 3.1},
  ],
};
const clips = [{
  start: 0,
  end: 10,
  section_label: 'verse',
  energy: 0.5,
  suggested_prompt_hint: '',
  beat_count: 8,
  duration_frames: 360,
}];
const plan = {image_prompt: 'A lantern in the dark.', video_prompt: 'The camera follows the light.'};

(async () => {
  const bundle = await esbuild.build({
    absWorkingDir: path.join(root, 'ui'),
    stdin: {
      contents: [
        "import React from 'react'; import {createRoot} from 'react-dom/client';",
        "import {useStore} from './src/stores/useStore';",
        "import {DirectorChat} from './src/components/Sidebar/DirectorChat';",
        'window.store = useStore;',
        "window.mount = () => {window.root = createRoot(document.getElementById('root')); window.root.render(<DirectorChat/>);};",
      ].join('\n'),
      resolveDir: path.join(root, 'ui'),
      loader: 'tsx',
    },
    bundle: true,
    write: false,
    jsx: 'automatic',
    tsconfig: path.join(root, 'ui', 'tsconfig.app.json'),
    nodePaths: [path.join(root, 'ui', 'node_modules')],
    define: {'process.env.NODE_ENV': '"development"'},
    logLevel: 'silent',
  });
  const browser = await playwright.chromium.launch({
    headless: true,
    ...(process.platform === 'win32'
      ? {executablePath: process.env.MAESTRO_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe'}
      : {}),
  });
  try {
    const page = await browser.newPage();
    const writes = [];
    const requests = [];
    page.on('pageerror', error => requests.push({pageError: error.message}));
    await page.route('**/*', async route => {
      const request = route.request();
      const endpoint = new URL(request.url()).pathname;
      const json = body => route.fulfill({json: body});
      if (endpoint === '/') {
        return route.fulfill({contentType: 'text/html', body: '<div id="root"></div>'});
      }
      if (request.method() !== 'GET') {
        writes.push({endpoint, body: request.postDataJSON()});
        if (endpoint === '/api/v1/director/v2/plan') {
          requests.push({endpoint, body: request.postDataJSON()});
          return json({clip_plans: [plan], planned_clips: clips});
        }
        return json({});
      }
      if (endpoint.includes('/model-options/')) {
        return json({
          model_type: decodeURIComponent(endpoint.split('/').pop()),
          fps: 24,
          frames_minimum: 5,
          frames_steps: 4,
          frames_maximum: 1000,
          default_num_inference_steps: 8,
          resolutions: ['1280x720'],
        });
      }
      if (endpoint === '/api/v1/director/music-clip-limits') {
        return json({fps: 24, frames_minimum: 5, frame_step: 4, hard_max_frames: 1000,
          recommended_frames: 240, max_frames: 1000, max_seconds: 40,
          recommended_seconds: 10, auto: true});
      }
      return json({});
    });

    await page.goto('http://director-lyric-editing.test');
    await page.addScriptTag({content: bundle.outputFiles[0].text});
    await page.evaluate(({analysis, clips}) => {
      const state = window.store.getState();
      state.directorReset();
      window.store.setState({
        sidebarMode: 'director',
        directorSkill: 'music_video',
        directorStep: 'review_video',
        directorLoading: false,
        directorAnalysis: analysis,
        directorPlannedClips: clips,
        directorClipPlans: [{...plan}],
        directorClipImages: [{clipIndex: 0, path: '/fixture/start.png'}],
        directorSceneDescription: 'A person follows a lantern through the night.',
        directorAudioPath: '/fixture/song.wav',
        directorShotImageGuidance: 'prompt_only',
        directorAutoMode: false,
        directorUseLyricsContext: true,
        servicesConfig: {use_director_v2: true},
      });
      window.mount();
    }, {analysis, clips});

    await page.getByRole('button', {name: /lyric segments/}).click();
    // The grouped (song-structure) view filters segments; this input must still
    // address lyrics[1], not the section-local row index 0.
    const secondLine = page.getByTestId('director-lyric-1');
    await secondLine.waitFor();
    assert.equal(await secondLine.evaluate(el => el.tagName), 'TEXTAREA',
      'lyric rows use wrapping textareas instead of single-line inputs');
    assert.equal(await secondLine.inputValue(), 'Misheard second line');
    const longLine = 'Carry the lantern home through the long and winding night until the morning comes again and the streets wake up and every window fills with quiet gold before the city starts to sing again';
    await secondLine.fill(longLine);
    const grownHeight = await secondLine.evaluate(el => parseFloat(el.style.height));
    assert.ok(grownHeight > 20, 'the field grows to show wrapped text instead of clipping it');
    await secondLine.press('Tab');

    const edited = await page.evaluate(() => window.store.getState().directorAnalysis.lyrics);
    assert.deepEqual(edited, [
      {start: 0, end: 2.4, text: 'Follow the light home', speaker: 'speaker_1'},
      {start: 3.1, end: 5.2, text: longLine, speaker: 'speaker_1'},
      {start: 6.0, end: 8.1, text: 'Third line', speaker: null},
    ], 'only the edited text changes; Whisper timings and speakers are preserved');
    assert.equal(await page.evaluate(() => window.store.getState().directorClipPlans.length), 0,
      'editing clears prompts generated from the old words');
    assert.equal(await page.evaluate(() => window.store.getState().directorClipImages.length), 0,
      'editing clears start images tied to the old prompts');
    assert.equal(await page.evaluate(() => window.store.getState().directorStep), 'style',
      'the user returns to visual planning setup after a late correction');
    assert.equal(writes.length, 0, 'inline editing is local and does not write to the app');

    await page.evaluate(async () => { await window.store.getState().directorPlanPrompts(); });
    const planRequest = requests.find(request => request.endpoint === '/api/v1/director/v2/plan');
    assert.deepEqual(planRequest.body.lyrics, edited, 'planning receives the corrected segment texts');

    // Short films use the same component with the flat lyric view.
    const shortAnalysis = {...analysis, lyrics: lyrics.map(segment => ({...segment})), song_structure: null};
    await page.evaluate(({shortAnalysis, clips}) => window.store.setState({
      directorSkill: 'short_film',
      shortFilmPath: 'audio',
      directorStep: 'style',
      directorAnalysis: shortAnalysis,
      directorPlannedClips: clips,
      directorClipPlans: [],
      directorClipImages: [],
    }), {shortAnalysis, clips});
    await page.getByRole('button', {name: /dialogue lines/}).click();
    const dialogueLine = page.getByTestId('director-lyric-0');
    await dialogueLine.waitFor();
    await dialogueLine.fill('Corrected spoken line');
    await dialogueLine.press('Tab');
    const shortLyrics = await page.evaluate(() => window.store.getState().directorAnalysis.lyrics);
    assert.equal(shortLyrics[0].text, 'Corrected spoken line');
    assert.equal(shortLyrics[0].start, 0);
    assert.equal(shortLyrics[0].end, 2.4);
    assert.equal(shortLyrics[0].speaker, 'speaker_1');

    assert.deepEqual(requests.filter(request => request.pageError), [], 'the Director UI reports no browser errors');
    console.log('Director lyric editing: grouped and flat rows, timing preservation, invalidation, and planner propagation passed');
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
