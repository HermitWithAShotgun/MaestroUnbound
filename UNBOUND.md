# Maestro Unbound

Private fork of [Blizaine/Maestro](https://github.com/Blizaine/Maestro) for HermitWithAShotgun. Maestro is a Pinokio app based on WanGP. This fork keeps upstream's license and attribution intact, including `LICENSE` and `app/LICENSE.txt` (WanGP Non-Commercial Evaluation License 1.1). Modifications here are non-commercial.

`main` is an unmodified mirror of upstream `main`, full history included, so future upstream merges stay ordinary merges. Local changes live on a branch and are merged through pull requests. `upstream-dev` is a snapshot of upstream's `dev` branch and is not where local fixes land.

The owner's Windows install was already on upstream commit `05f5677ff30e8fd4d1ad890be8752ee9ef4f6583` ("Organize repository layout and protect private maintainer notes"), which is current upstream `main`. Its parent is `78a376fa30baeed361c9a4df34182deee0367cd4` ("Refresh README overview, screenshot and update history"). The layout commit does not change the three Python files patched below, so there was no drift to reconcile between the install and current `main`.

## Local changes

Helper names start with `_lah_` or `_LAH_`. Defaults match the owner's running install. Set a switch to `0` or `1` in the environment before starting Maestro. `MAESTRO_PHYSICAL_LEDGER` is read when the planner module is imported, so changing it needs a fresh process. The others are read on each call.

### Remote LLM / Ollama (`app/services/llm_service.py`)

- When a remote provider is asked not to think (`enable_thinking` is false) and the request does not already set `reasoning_effort`, the payload sends `reasoning_effort=none`. No switch. Local and non-remote providers are unchanged.
- Each remote request prefixes the first message with a random `[request xxxx]` nonce so a stale prompt cache cannot replay a generation that never stops. `MAESTRO_REMOTE_NONCE=0` disables it.
- Remote non-streaming completions are read as a stream and the connection is closed at `max_tokens + 32`, because some Ollama builds ignore `max_tokens` on `/v1/chat/completions` and hold the only server slot. `MAESTRO_REMOTE_TOKEN_GUARD=0` disables it and uses the original blocking request.

### Music-video planner fallbacks (`app/services/director/planners/music_video.py`)

- The strict `physical_state` continuity ledger is skipped for every video model, the same exception upstream already makes for MiniMax H3. `MAESTRO_PHYSICAL_LEDGER=1` restores the ledger.
- The song-outline token budget is `max(4096, 400 * groups + 2048)` instead of `max(2048, 160 * groups + 1024)`. No switch.
- A missing or unexpected `image_source` becomes `original` on the first clip and `previous` after that. No switch. This still happens when the field fillers below are disabled.
- `_lah_fill_missing_clip_fields` and `_lah_fill_missing_clip_structure` fill incomplete LLM clip rows from an alias, the previous clip, or the clip's own prompt instead of failing the plan. `MAESTRO_STRICT_CLIP_FIELDS=1` disables those fillers.
- Text-only plans with no reference assets repeat the character's full wardrobe in every `video_prompt` and prefer `continuous` continuity unless place, time, or subject actually changes. No switch. MiniMax H3 is left to its own direct-reference rules.

### Lyric sync and typed lyrics

- When lyric guidance is on, each outline timeline item includes `sung_lyrics` for its own time window, and the outline prompt gets a `LYRIC SYNC` instruction so imagery from a line lands in the clip where it is sung. `app/services/director/lyrics_context.py` uses a matching sync-oriented `lyric_visual_policy`. `MAESTRO_LYRIC_SYNC=0` restores upstream's thematic-inspiration policy and omits `sung_lyrics`.
- `_lah_align_typed_lyrics` replaces Whisper's wording with lyrics typed into the concept prompt, keeping Whisper's timing. It leaves the transcript alone when fewer than four typed lines are found or too few lines match. `MAESTRO_TYPED_LYRICS=0` disables it.

### Download helper (not part of the app)

`unbound/extras/` holds `maestro_curl_download.py` and `maestro_curl_download.pth`. Those were installed in the Python environment's site-packages on the owner's machine. They are archived here only. The app does not import them. See `unbound/extras/README.md`.

## Maintainer: syncing with upstream

Do this from a clone of this private repo. `main` should stay a mirror; put any conflict resolution on a branch if you are not ready to update `main` itself.

```bash
git remote add upstream https://github.com/Blizaine/Maestro.git   # once
git fetch upstream
git checkout main
git merge upstream/main
```

Upstream history is already this repo's history, so the merge is a normal fast-forward when nobody has committed on `main`. If a local pull request has been merged into `main`, git will merge and may conflict.

Conflicts in the three patched files usually sit inside the `_lah_` / `_LAH_` blocks or the few call sites next to them (`reasoning_effort`, the remote completion request, `ignore_physical_state_ledger`, the outline prompt, clip-row validation, `lyric_visual_policy`). Keep both sides when upstream changed surrounding code and the local block still applies. Re-read the switches above after a messy merge so a conflict resolution does not drop an env-var check.

Then:

```bash
python -m py_compile app/services/llm_service.py \
  app/services/director/planners/music_video.py \
  app/services/director/lyrics_context.py
python tests/test_unbound_local_fixes.py
python tests/test_director_lyrics_context.py
```

Optional: `git fetch upstream dev && git push origin FETCH_HEAD:upstream-dev` to refresh the `upstream-dev` branch. Do not merge `dev` into `main` unless you mean to.

Do not rewrite or squash upstream commits. Do not replace `LICENSE` or `app/LICENSE.txt`.
