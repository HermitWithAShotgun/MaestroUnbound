# Maestro Unbound

Private fork of [Blizaine/Maestro](https://github.com/Blizaine/Maestro) for HermitWithAShotgun. Maestro is a Pinokio app based on WanGP. This fork keeps upstream's license and attribution intact, including `LICENSE` and `app/LICENSE.txt` (WanGP Non-Commercial Evaluation License 1.1). Modifications here are non-commercial.

`main` contains upstream history, so `git merge upstream/main` stays an ordinary merge. Local work lands on top of that history. Do not rebase or squash an upstream merge.

## Upstream sync — v4.6.0

This fork is synced to Maestro **v4.6.0**, upstream `main` tip `e045e83` ("Release Maestro v4.6.0"). That is an ordinary merge of `upstream/main` (remote `origin`), picking up the Dev preview (`5942077`), isolated test fixtures (`25bd9ba`), the Dev fixes (`fc07dd2`), and the release (`e045e83`) on top of the v4.5.1 sync. `VERSION` is `4.6.0`. `LICENSE` and `app/LICENSE.txt` were left as upstream has them.

The merge auto-merged with zero conflicts, including `_finalize_payload` where both sides edit. v4.6.0 adds experimental ACE Music V1 Flash (local vocals/instrumentals, Windows x64 + NVIDIA), Ideogram 4.6 Dev INT8, opt-in CodecOPSD compression for H3 Full References, storage-deletion previews, and a `model_architecture()` helper that routes imported Civitai H3 checkpoints by architecture instead of model-id prefix. `planner_revision` stays 31.

v4.6.0 does not fix the same problems as the Dec 2 fork commits below. The remote allowlist still strips `enable_thinking`/`chat_template_kwargs` and has no penalty-rejection memory, `unload_model()` is still unconditional, and `music_arc.py` plus the advisory contract are untouched. No local patch was dropped.

One upstream change is complementary rather than overlapping: `_event_action_signature()` in `music_narrative_row_issue()` stops *exact* repeated source actions from counting as "performed early", which pairs with the local paraphrase-acceptance tier (upstream: identical repeats across clips; local: reworded beats). Both stay.

Verified after the merge: 284 merge-sensitive tests OK; full unittest suite 6165 tests with only the 75 pytest-loader errors (pytest absent from `env-rtx50`, same pattern as CI's separate pytest job) and the one pre-existing ffmpeg failure in an area v4.6.0 does not touch; UI lint and production build OK; merged modules import and `generate()` accepts `image_paths` for the new `describe_image()`.

The earlier v4.3.1 (`e2e49cd`, PR #16) and v4.5.1 (`feab7a1`) syncs are still in this history; their notes remain accurate for those steps.

## Local patches on this branch

These are the commits on `main` after `ddf6932`. None of them is behind an environment switch. v4.3.1 through v4.6.0 did not replace any of them.

### TensorFold / remote payload (`884a21d`)

`app/services/llm_service.py`:

- A remote endpoint that rejects non-zero `presence_penalty` or `frequency_penalty` is remembered, and later requests to that endpoint omit those fields.
- Forced-off structured Director calls keep `enable_thinking=false` and `chat_template_kwargs`. Endpoints that reject those fields are remembered.
- OpenAI-compatible providers can receive a strict wrapped shot JSON Schema. Remote providers use the non-strict object schema (`_remote_structured_response_format`); OpenAI uses the strict one. Both require `remote_json_schema=True`.

`app/services/director/physical_continuity.py` and the music-video planner:

- `physical_state` facts keep the exact shape and reject extra keys.
- Blank non-H3 scene fields are filled with inert placeholders.
- A generic physical ledger is discarded on an actorless background shot.

`ui/src/components/Sidebar/DirectorChat.tsx` and `useStore.ts`:

- Inline lyric editors correct one recognized Whisper line without changing its timing or speaker (`directorSetLyricText`).

### Remote LLM across local VRAM unloads (`e4ce3c4`)

- `unload_model()` unloads the local model only. A remote model needs `unload_remote_instance()`.
- The idle auto-unload does not touch remote or OpenAI-compatible providers.
- A Director batch failure keeps the original transport or setup error instead of hiding it behind a row-count validation error.

### Graded whole-song music arc (`5429f33`, `7453bdc`)

- A structurally valid `source_event_clips` map completes the plan. Per-row action diagnostics are notes, not a hard abort.
- Candidates are graded by how many assigned groups carry their source action. The model answer wins ties. The deterministic reconstruction only rescues a rejected or partial answer.
- `recover_music_arc_event_map()` spreads unmapped events between neighbouring matches instead of raising.
- A paraphrased beat is accepted only when every source content word of that action appears in the same sentence with the requested actor and target. Wrong-actor, wrong-target, and negated rows still fail.
- The shared batch runner can keep the last rejected tail row when the caller passes `final_row_fallback`. Field, timing, cast, and allocation faults still raise.
- Accepted rows and their notes stay in the resume checkpoint. H3 prompt preflight uses the same graded contract.
- Actor aliases skip sentence-initial directive verbs and other grammar words, so an imperative scene brief does not invent a fake actor.

### Test alignment (`624894a`)

Remote capability keys use the normalized OpenAI-compatible base URL (`/v1` dropped). Planning-budget tests unwrap an object-root shot grammar before checking each row.

## Older `_lah_` patches are not on this branch

The `_lah_` / `_LAH_` helpers and their environment switches are not in this tree. They last lived on `backup-before-maestro-patches` (`45bb049`, the v4.1.1 Unbound fork). That history shares `ae94a2d` ("Release Maestro v4.1.1 with H3 Image VRAM fix") with current `main` and was not merged forward when `main` followed upstream through v4.2.0, v4.3.0, and v4.4.0–v4.6.0. Neither the v4.3.1, v4.5.1, nor v4.6.0 merge deleted them, and none brought them back. None of those upstream versions implement those switches, so none was dropped because upstream now fixes the same problem.

Not present here:

- `MAESTRO_REMOTE_NONCE`, `MAESTRO_REMOTE_TOKEN_GUARD`
- `MAESTRO_PHYSICAL_LEDGER`, `MAESTRO_STRICT_CLIP_FIELDS`
- `MAESTRO_STRICT_NARRATIVE`, `MAESTRO_NARRATIVE_MAX_EVENTS`, `MAESTRO_NARRATIVE_STORY_ORDER`
- `MAESTRO_STABLE_SEED`, `MAESTRO_LYRIC_SYNC`, `MAESTRO_TYPED_LYRICS`
- `_lah_fill_missing_clip_fields`, `_lah_align_typed_lyrics`, `_director_stable_seed`
- The review-shot-prompts pause, Edit setup & re-plan, and per-shot Flux character-reference filter from that branch
- `unbound/extras/maestro_curl_download.py` (archived helper, not imported by the app)

`_lah_repair_music_arc_assignments` and `MAESTRO_MUSIC_ARC_AUTOREPAIR` were already removed on that older branch. Upstream's one-shot `source_event_clips` repair had replaced that guess, and the Dec 2 graded planner is the local behavior on this branch. Do not put that clamp back.

The full write-up of those switches is `UNBOUND.md` at `45bb049`.

## Maintainer: syncing with upstream

```bash
git remote add upstream https://github.com/Blizaine/Maestro.git   # once
git fetch upstream
git checkout -b sync/upstream-<version>
git merge --no-ff upstream/main
```

Keep the Dec 2 patches above when both sides edit the same file. Keep both sides when upstream changed surrounding code and the local block still applies. If an upstream commit fixes the same problem as one of those patches, drop the local copy and say so in this file.

Do not rewrite or squash upstream commits. Do not replace `LICENSE` or `app/LICENSE.txt`.

After a sync:

```bash
python -m py_compile app/services/llm_service.py \
  app/services/director/planners/music_video.py \
  app/services/director/music_narrative.py \
  app/services/director/music_arc.py \
  app/services/director/physical_continuity.py \
  app/services/director_pipeline.py
python -m pytest -q tests/test_llm_remote_payload.py tests/test_director_music_arc.py \
  tests/test_director_music_narrative_integration.py tests/test_director_music_planning_budget.py \
  tests/test_director_music_state_proposals.py tests/test_director_physical_continuity.py \
  tests/test_long_form_director_planning.py
```
