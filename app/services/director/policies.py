"""
Shared Prompt Policies — centralized rules enforced across all skills and render modes.

Instead of duplicating long rule prose in every system prompt, policies are defined
here as structured data + helper functions that renderers and validators consume.
"""

from __future__ import annotations
import os
import re
from dataclasses import dataclass
from typing import Optional

from .schema import ShotPlan, ProductionPlan, CharacterProfile, CameraPlan


# ── Policy Configuration ─────────────────────────────────────────────

@dataclass
class PromptPolicy:
    """Toggleable policy flags — renderers and validators check these."""
    no_character_names_outside_dialogue: bool = True
    dialogue_in_quotes: bool = True
    chronological_action: bool = True
    single_paragraph: bool = True
    present_tense: bool = True
    no_montage_language: bool = True
    physical_emotion_only: bool = True
    explicit_camera_language: bool = True
    re_describe_characters_every_shot: bool = True
    no_meta_language_in_image_prompts: bool = True
    no_action_in_image_prompts: bool = True


# Default policy — all rules enabled
DEFAULT_POLICY = PromptPolicy()


# ── Anti-Pattern Definitions ─────────────────────────────────────────

# Words/phrases that should never appear in single-shot video prompts
MONTAGE_LANGUAGE = [
    "montage", "quick cuts", "cut to", "series of shots",
    "rapid cuts", "jump cut", "intercut", "cross-cut",
    "smash cut", "match cut", "dissolve to", "fade to",
    "transition to", "we see", "next we see",
]

# Meta-language that shouldn't appear in image prompts
IMAGE_META_LANGUAGE = [
    "preserve", "maintain", "keep unchanged", "keep the same",
    "don't change", "same as before", "as in the reference",
    "remain", "stays the same", "unaltered",
]

# Abstract emotion labels — prefer physical cues instead
ABSTRACT_EMOTIONS = [
    "feeling happy", "feeling sad", "feeling angry",
    "shows emotion", "emotional moment", "with emotion",
    "conveys sadness", "expresses joy",
]

# Vague camera language — prefer explicit terms
VAGUE_CAMERA = [
    "cinematic camera", "dramatic camera", "interesting angle",
    "cool shot", "nice framing", "creative camera",
    "camera does something", "dynamic camera work",
]

# Action verbs that don't belong in static image prompts
IMAGE_ACTION_VERBS = [
    "walks", "runs", "dances", "jumps", "turns",
    "raises hand", "waves", "throws", "catches",
    "speaks", "says", "whispers", "shouts",
    "moves toward", "steps", "reaches",
]


# ── Character Description Helpers ────────────────────────────────────

def describe_character(char: CharacterProfile, include_wardrobe: bool = True) -> str:
    """Build a visual description string for a character (no names)."""
    parts = [char.physical_description]
    if include_wardrobe and char.wardrobe:
        parts.append(char.wardrobe)
    return ", ".join(parts)


def resolve_subjects_text(shot: ShotPlan, plan: Optional[ProductionPlan] = None) -> str:
    """Build a text description of all subjects on screen for prompt injection."""
    if not shot.subjects_on_screen:
        return ""
    parts = []
    for subj in shot.subjects_on_screen:
        desc = subj.visual_description
        if subj.character_id and plan:
            char = plan.get_character(subj.character_id)
            if char:
                desc = describe_character(char)
        if subj.position_or_relation:
            desc += f", {subj.position_or_relation}"
        parts.append(desc)
    if len(parts) == 1:
        return parts[0]
    return " and ".join([", ".join(parts[:-1]), parts[-1]]) if len(parts) > 2 else " and ".join(parts)


# ── Dialogue Formatting ──────────────────────────────────────────────

def format_dialogue_for_video(shot: ShotPlan, plan: Optional[ProductionPlan] = None) -> str:
    """Format dialogue beats into prose suitable for video prompts.

    Returns text like: 'The woman in red says "Hello there" with a warm smile,
    then the man in the suit replies "Welcome back" while nodding.'
    """
    if not shot.dialogue_beats:
        return ""

    lines = []
    for beat in shot.dialogue_beats:
        # Build speaker description
        speaker_desc = "a person"
        if beat.speaker_id and plan:
            char = plan.get_character(beat.speaker_id)
            if char:
                speaker_desc = describe_character(char, include_wardrobe=False)

        # Build the line
        parts = [f'{speaker_desc} says "{beat.spoken_text}"']
        if beat.delivery:
            parts.append(f"{beat.delivery}")
        if beat.physical_cue:
            parts.append(f"{beat.physical_cue}")
        lines.append(", ".join(parts))

    return ". ".join(lines)


def format_dialogue_metadata(shot: ShotPlan) -> list[str]:
    """Format dialogue as metadata strings for clip plan output."""
    if not shot.dialogue_beats:
        return []
    return [
        f"{beat.speaker_id or 'unknown'}: \"{beat.spoken_text}\""
        for beat in shot.dialogue_beats
    ]


# ── Camera Description ───────────────────────────────────────────────

def format_camera_text(cam: "CameraPlan") -> str:
    """Build a natural camera description from CameraPlan fields."""
    parts = []

    # Framing first
    parts.append(cam.framing)

    # Angle
    if cam.angle:
        parts.append(cam.angle)

    # Movement
    if cam.movement:
        intensity_prefix = {
            "static": "steady",
            "subtle": "gentle",
            "moderate": "",
            "dynamic": "energetic",
        }.get(cam.movement_intensity, "")
        if intensity_prefix:
            parts.append(f"{intensity_prefix} {cam.movement}")
        else:
            parts.append(cam.movement)

    # Lens feel
    if cam.lens_feel:
        parts.append(cam.lens_feel)

    return ", ".join(parts)


# ── Action Beat Assembly ─────────────────────────────────────────────

def format_action_sequence(shot: ShotPlan) -> str:
    """Assemble action beats into chronological prose."""
    beats = list(shot.action_beats)
    if shot.performance_beats:
        beats.extend(shot.performance_beats)
    if not beats:
        return ""
    return ". ".join(beats)


# ── Environment & Style Block ────────────────────────────────────────

def format_scene_setting(shot: ShotPlan) -> str:
    """Build environment + lighting + mood + style text."""
    parts = []
    if shot.environment:
        parts.append(shot.environment)
    if shot.lighting:
        parts.append(shot.lighting)
    if shot.mood:
        parts.append(f"{shot.mood} atmosphere")
    if shot.visual_style:
        parts.append(shot.visual_style)
    return ", ".join(parts)


# ── Detection Helpers (used by validators) ───────────────────────────

def detect_anti_patterns(text: str, mode: str) -> list[str]:
    """Scan prompt text for policy violations. Returns list of warnings."""
    warnings = []
    text_lower = text.lower()

    # Check montage language (all video modes)
    if mode in ("t2v", "i2v", "a2v", "retake", "extend"):
        for phrase in MONTAGE_LANGUAGE:
            if phrase in text_lower:
                warnings.append(f"Montage language detected: '{phrase}' — single-shot prompts cannot use this")

    # Check image-specific anti-patterns
    if mode == "image_gen":
        for phrase in IMAGE_META_LANGUAGE:
            if phrase in text_lower:
                warnings.append(f"Meta-language in image prompt: '{phrase}' — use action verbs instead")
        for verb in IMAGE_ACTION_VERBS:
            if verb in text_lower:
                warnings.append(f"Action verb in image prompt: '{verb}' — image prompts describe static frames only")

    # Check vague camera language (all modes)
    for phrase in VAGUE_CAMERA:
        if phrase in text_lower:
            warnings.append(f"Vague camera language: '{phrase}' — use explicit camera terms")

    # Check abstract emotions
    for phrase in ABSTRACT_EMOTIONS:
        if phrase in text_lower:
            warnings.append(f"Abstract emotion: '{phrase}' — use visible physical cues instead")

    return warnings


def detect_character_names_in_prompt(text: str, characters: Optional[list[CharacterProfile]] = None) -> list[str]:
    """Check if character names appear outside of quoted dialogue."""
    if not characters:
        return []

    warnings = []
    # Remove quoted dialogue before checking
    text_without_dialogue = re.sub(r'"[^"]*"', '', text)
    text_without_dialogue = re.sub(r"'[^']*'", '', text_without_dialogue)

    for char in characters:
        if char.display_name and len(char.display_name) > 2:
            if char.display_name.lower() in text_without_dialogue.lower():
                warnings.append(
                    f"Character name '{char.display_name}' used outside dialogue — "
                    f"describe by appearance instead"
                )
    return warnings


# ── Prompt Compression Helpers ───────────────────────────────────────

_REDUNDANT_ADJECTIVE_PATTERNS = [
    (r'\b(very|really|extremely|incredibly|absolutely)\s+', ''),  # intensity modifiers
    (r'\b(beautiful|gorgeous|stunning)\s+(beautiful|gorgeous|stunning)\b', r'\1'),  # doubled
]

_FILLER_PHRASES = [
    "in this scene", "we can see", "the scene shows",
    "the viewer sees", "it appears that", "there is a",
    "we are shown", "the shot reveals", "it is clear that",
]


def compress_prompt_text(text: str) -> tuple[str, int]:
    """Remove redundancy and filler from prompt text.

    Returns (compressed_text, chars_removed).
    """
    original_len = len(text)
    result = text

    # Remove filler phrases
    for filler in _FILLER_PHRASES:
        result = re.sub(re.escape(filler), '', result, flags=re.IGNORECASE)

    # Remove redundant adjective patterns
    for pattern, replacement in _REDUNDANT_ADJECTIVE_PATTERNS:
        result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)

    # Collapse multiple spaces
    result = re.sub(r'  +', ' ', result).strip()

    # Collapse multiple commas/periods
    result = re.sub(r',\s*,', ',', result)
    result = re.sub(r'\.\s*\.', '.', result)

    return result, original_len - len(result)


# ── System Prompt Builders (compact rule blocks for LLM) ─────────────

def _lah_canonical_wardrobe_enabled() -> bool:
    """Repeat one head-to-toe look in every prompt.

    ``MAESTRO_CANONICAL_WARDROBE=0`` restores the upstream reference-image
    guide, which tells the model not to name garments.
    """

    return os.environ.get("MAESTRO_CANONICAL_WARDROBE", "1") != "0"


_LAH_REFERENCE_CANONICAL_RULES = (
    "CHARACTER RULES (REFERENCE IMAGE):\n"
    "- NEVER use character names in image_prompt, video_prompt, "
    "keyframe_prompts, window_prompts, or subjects_on_screen "
    "visual_description. Names are allowed only inside quoted dialogue.\n"
    "- The reference image supplies IDENTITY: face, build, age, and gender. "
    "Keep the screenplay's age and role descriptor exactly (teen boy, "
    "elderly woman, young girl) and anchor the person as "
    "\"[descriptor] from the reference image\". Do not turn a teen into an adult "
    "or a girl into a woman.\n"
    "- Later video shots do not see that reference. Models such as LTX 2.5 "
    "use it for the first character image and then follow the text alone. "
    "Define ONE canonical head-to-toe appearance per character and copy that "
    "exact wording into every video_prompt, keyframe_prompt, window_prompt, "
    "and image_prompt where the character appears. Do not paraphrase, "
    "shorten, or replace it with a color-only label such as \"the woman in red\". "
    "An image-edit guide may still forbid garment names inside an image_prompt "
    "that directly edits the reference; the video_prompt must repeat the "
    "canonical wording anyway.\n"
    "- The canonical wording names hair, clothing (garment types, colors, "
    "materials, layers, visible footwear), accessories, and distinctive "
    "features such as implants. Take it from the reference when the story "
    "does not change the look.\n"
    "- If the story genuinely changes the outfit or a feature, write the new "
    "head-to-toe wording in full, then reuse that new wording in every later "
    "shot. A color hint is not a wardrobe."
)


def build_character_rules_block(
    has_reference: bool,
    characters: Optional[list[CharacterProfile]] = None,
    *,
    preserve_names: bool = False,
) -> str:
    """Build the character-related rules block for LLM system prompts."""
    if preserve_names:
        base = (
            "H3 CHARACTER RULES:\n"
            "- Preserve every user-supplied proper character/person name and "
            "series, film, or franchise in video prompts exactly as written.\n"
            "- Keep the proper name together with useful visible traits; never "
            "collapse a named identity to a generic man, woman, or character.\n"
            "- Do not invent names that the user or screenplay did not supply."
        )
    elif has_reference and not _lah_canonical_wardrobe_enabled():
        from .guide_loader import load_guide
        base = load_guide("character_identification_rules.md")
        if not base:
            base = "CHARACTER RULES:\n- Describe characters by appearance, not names."
    elif has_reference:
        # The reference-image guide forbids naming garments because it assumes
        # every later shot still sees the photo. Video models such as LTX 2.5
        # only use that photo for the first character image, so the omitted
        # hair, clothes, and implants are invented again on the next cut.
        base = _LAH_REFERENCE_CANONICAL_RULES
    else:
        # No reference image exists, so the reference-image guidance (which
        # bans naming garments because "the reference already shows them")
        # would strip every wardrobe description.  Without a visual anchor the
        # video model re-invents clothing on every independently generated
        # shot, so require one canonical wardrobe repeated verbatim instead.
        base = (
            "CHARACTER RULES (NO REFERENCE IMAGE):\n"
            "- NEVER use character names in image_prompt, video_prompt, "
            "keyframe_prompts, window_prompts, or subjects_on_screen "
            "visual_description. Names are allowed only inside quoted dialogue.\n"
            "- No reference image exists in this workflow. The image/video "
            "model has no visual memory between shots, so every prompt must "
            "restate the character's concrete appearance.\n"
            "- Define ONE canonical head-to-toe wardrobe per character "
            "(garment types, colors, materials, layers, accessories, visible "
            "footwear) and copy that exact wording into every prompt where the "
            "character appears. Do not paraphrase, shorten, or vary it.\n"
            "- If the outfit genuinely changes, show the change visibly and "
            "then reuse the new wardrobe wording in every later shot.\n"
            "- Keep age, gender, body type, hair, face, and distinguishing "
            "features identical in every shot."
        )

    lines = [base]
    canonical_reference = (
        has_reference
        and not preserve_names
        and _lah_canonical_wardrobe_enabled()
    )
    if canonical_reference:
        lines.append(
            "- The reference photo supplies IDENTITY (face, build, age, gender). "
            "It does not stand in for the canonical head-to-toe wording. Every "
            "later prompt repeats that wording because the video model will not "
            "see the photo again."
        )
        lines.append(
            "- A real story change, such as armor or a removed jacket, is written "
            "as a new full head-to-toe description. That new wording is then "
            "copied verbatim. Do not keep describing the reference outfit after "
            "the story has changed it, and do not invent a new outfit when it "
            "has not."
        )
    elif has_reference:
        # IMPORTANT: this rule split is the fix for the "user uploads
        # selfie tagged 'man in black', screenplay turns him into a
        # knight, future shot prompts keep saying 'man in black' and
        # the image generator never renders armor" bug. The reference
        # photo supplies IDENTITY (face, body type, gender). The
        # CURRENT shot's costume/role/state comes from the screenplay.
        # Telling the LLM to "base descriptions on the reference photo"
        # without this distinction made it freeze the user's reference
        # outfit into every downstream prompt.
        lines.append(
            "- The reference photo supplies IDENTITY (face, build, gender, "
            "approximate age). It does NOT freeze the character's costume "
            "or role for the rest of the story."
        )
        lines.append(
            "- Describe each character's APPEARANCE in each shot based on "
            "what the SCREENPLAY says they look like in that scene — costume, "
            "armor, props, state (wet hair, torn clothing, etc.). The "
            "screenplay overrides the reference photo's costume."
        )
        lines.append(
            "- Example: reference photo shows 'man in black t-shirt'. "
            "Screenplay says character is a knight. Shot descriptions: "
            "'tall man in gleaming silver plate armor' (NOT 'man in black')."
        )
    if characters:
        lines.append(
            "- Character reference (retain each supplied name/label with its visual description):"
            if preserve_names
            else "- Character reference (use ONLY the visual descriptions below, never names):"
        )
        for c in characters:
            desc = describe_character(c)
            if preserve_names and c.display_name:
                lines.append(f"  * {c.id} / {c.display_name}: {desc}")
            else:
                # Do NOT include display_name in image-driven workflows —
                # image models need visible descriptions, not bare names.
                lines.append(f"  * {c.id}: {desc}")
        lines.append(
            "- The descriptions above are CANONICAL identity and wardrobe "
            "references. Repeat their hair, clothing, accessories, and "
            "distinctive features verbatim in every shot. The reference photo "
            "is for identity, not a substitute for that wording."
            if canonical_reference
            else "- The descriptions above are CANONICAL identity and wardrobe "
            "references. Repeat their wardrobe wording verbatim in every shot."
            if not has_reference
            else "- The descriptions above are REFERENCE-PHOTO descriptions. "
            "If the screenplay transforms a character (e.g. into a knight, "
            "wizard, vampire, queen), describe them as transformed in shot "
            "prompts. The reference photo is for IDENTITY only."
        )
    return "\n".join(lines)


def build_video_rules_block() -> str:
    """Build the video prompt rules block for LLM system prompts."""
    from .guide_loader import load_guide
    return load_guide("video_prompt_rules.md") or "VIDEO PROMPT RULES:\n- One flowing paragraph, present tense."


def build_camera_style_block() -> str:
    """Build the adaptive camera style guidance."""
    from .guide_loader import load_guide
    return load_guide("camera_style_guidance.md") or "CAMERA STYLE:\n- Match complexity to content."
