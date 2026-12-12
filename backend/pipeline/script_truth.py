"""
Script-as-Truth alignment, deduplication, and Animal Documentary QC guards.

Rules enforced:
1. Transcript (speech.json) provides TIMING BOUNDARIES only.
   The master script text is the ONLY source of truth for numbers, dates, names, and wording.
2. Consecutive repeated phrases (4+ words) are deduplicated and flagged in QC.
3. Real named people from the script must never have generated photoreal faces.
4. Exact same figure + visual_type may appear at most twice per film.
5. Average still-image duration must be <= 4.0s (split longest still beats, never cut data visuals).
6. No two consecutive stills share near-identical subject+setting+framing.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter
from typing import Dict, List, Optional, Sequence, Set, Tuple

from app.models.scene import VisualScene

_WORD_RE = re.compile(r"\S+")
_ALNUM_RE = re.compile(r"[a-zA-Z0-9äöüÄÖÜß]+")
_NUM_TOKEN_RE = re.compile(r"\b\d{1,3}(?:[.,]\d{3})+|\b\d+(?:[.,/–-]\d+)*\b")

_DATA_MAP_TYPES = {"bar_chart", "chart", "data_card", "map_spread", "territory_markers"}
_NON_STILL_TYPES = _DATA_MAP_TYPES | {"motion_clip"}

_FACE_TERMS = (
    "face", "portrait", "close-up", "closeup", "weathered face", "expression",
    "eyes", "gaze", "smiling", "frowning", "headshot", "looking intently",
)

# Common German sentence-initial/non-person capitalized words to exclude when detecting names
_GERMAN_STOP_CAPS = {
    "Am", "Im", "In", "Der", "Die", "Das", "Ein", "Eine", "Einen", "Einer", "Eines",
    "Und", "Oder", "Aber", "Doch", "Weil", "Dass", "Wenn", "Als", "Nach", "Vor", "Von",
    "Aus", "Bei", "Mit", "Für", "Auf", "Über", "Unter", "Seit", "Bis", "Durch", "Ohne",
    "Heute", "Dort", "Hier", "Nun", "Wie", "Was", "Wer", "Wo", "Warum", "Zwischen",
    "Viele", "Mehr", "Kaum", "Jeder", "Jede", "Jedes", "Zwei", "Drei", "Vier", "Fünf",
    "Sechs", "Sieben", "Acht", "Neun", "Zehn", "Anfang", "Ende", "Morgen", "Nachts",
    "So", "Es", "Er", "Sie", "Wir", "Ihr", "Man", "Noch", "Nur", "Auch", "Schon",
    "Deutschland", "Deutschlands", "Hessen", "Nordhessen", "Brandenburg", "Berlin",
    "Kassel", "Edersee", "Edersees", "Wolfshagen", "Europa", "Europas", "Nordamerika",
    "Bundesrepublik", "Bundesregierung", "Bundestag", "Europäischen", "Union",
    "Deutscher", "Jagdverband", "Müritz", "Nationalpark", "Waschbär", "Waschbären",
    "April", "August", "November", "Jahr", "Jahre", "Jahren", "Jagdjahr", "Millionen",
}

_PERSON_TITLE_RE = re.compile(
    r"(?:Forstmeister|Freiherr|Doktor|Dr\.|Prof\.|Professor|Herr|Frau)\s+"
    r"([A-ZÄÖÜ][a-zäöüß]+(?:\s+(?:von|zu|de|der|Freiherr|[A-ZÄÖÜ][a-zäöüß]+)){0,4})"
)

_PERSON_CONTEXT_RE = re.compile(
    r"\b([A-ZÄÖÜ][a-zäöüß]{2,}\s+[A-ZÄÖÜ][a-zäöüß]{2,})\b"
)


def _norm_tok(token: str) -> str:
    m = _ALNUM_RE.findall(token.lower())
    return "".join(m)


def deduplicate_repeated_phrases(text: str, min_phrase_words: int = 3, max_phrase_words: int = 12) -> str:
    """Removes consecutive duplicated phrases (e.g. 'im Kurs der letzten Kriegstage' repeated 3x)."""
    if not text:
        return ""
    words = text.split()
    if len(words) < min_phrase_words * 2:
        return " ".join(words)

    changed = True
    while changed:
        changed = False
        n = len(words)
        i = 0
        out: List[str] = []
        while i < n:
            matched_len = 0
            upper = min(max_phrase_words, (n - i) // 2)
            for plen in range(upper, min_phrase_words - 1, -1):
                a = [_norm_tok(w) for w in words[i : i + plen]]
                b = [_norm_tok(w) for w in words[i + plen : i + 2 * plen]]
                if a == b and all(a):
                    matched_len = plen
                    break
            if matched_len > 0:
                out.extend(words[i : i + matched_len])
                i += matched_len * 2
                changed = True
            else:
                out.append(words[i])
                i += 1
        words = out
    return " ".join(words)


def find_repeated_phrase_in_text(text: str, min_words: int = 4) -> Optional[str]:
    """Returns the first repeated phrase of >= min_words inside a single scene's Words, or None."""
    words = [w for w in (text or "").split() if _norm_tok(w)]
    n = len(words)
    if n < min_words * 2:
        return None
    norm = [_norm_tok(w) for w in words]
    seen: Dict[Tuple[str, ...], int] = {}
    for i in range(0, n - min_words + 1):
        gram = tuple(norm[i : i + min_words])
        if gram in seen and i >= seen[gram] + min_words:
            return " ".join(words[i : i + min_words])
        seen.setdefault(gram, i)
    return None


def align_scenes_to_script(
    scenes: List[VisualScene],
    script_text: str,
) -> List[VisualScene]:
    """
    Replaces each scene's `narration_excerpt`, `start_word`, and `end_word` with the
    exact corresponding span from `script_text` using monotonic fuzzy alignment.
    Transcript timings (`start`, `end`, `duration`) are preserved untouched.
    """
    if not scenes or not (script_text or "").strip():
        return scenes

    script_words = _WORD_RE.findall(script_text.strip())
    script_norm = [_norm_tok(w) for w in script_words]
    n_script = len(script_words)
    if n_script == 0:
        return scenes

    # Build a single flat transcript word stream with per-scene target span length
    cleaned_excerpts = [deduplicate_repeated_phrases(sc.narration_excerpt or "") for sc in scenes]
    trans_words: List[str] = []
    scene_word_counts: List[int] = []
    for ex in cleaned_excerpts:
        ws = _WORD_RE.findall(ex)
        trans_words.extend(ws)
        scene_word_counts.append(len(ws))

    trans_norm = [_norm_tok(w) for w in trans_words]
    n_trans = len(trans_norm)
    if n_trans == 0:
        return scenes

    # Global monotonic SequenceMatcher alignment from transcript tokens -> script tokens
    sm = difflib.SequenceMatcher(None, trans_norm, script_norm, autojunk=False)
    trans_to_script: List[Optional[int]] = [None] * n_trans
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                trans_to_script[i1 + k] = j1 + k
        elif tag == "replace" and (i2 - i1) > 0 and (j2 - j1) > 0:
            # Linearly interpolate inside replace blocks so ASR errors map cleanly to the script word
            span_i = i2 - i1
            span_j = j2 - j1
            for k in range(span_i):
                mapped = j1 + min(span_j - 1, int(round((k / max(1, span_i)) * span_j)))
                trans_to_script[i1 + k] = mapped

    # Slice script words per scene monotonically without dropping words between scenes
    t_cursor = 0
    s_cursor = 0
    for idx, sc in enumerate(scenes):
        cnt = scene_word_counts[idx]
        t_start = t_cursor
        t_end = t_cursor + cnt
        t_cursor = t_end

        if idx == len(scenes) - 1:
            new_s_end = n_script
        else:
            mapped_end = None
            for p in range(min(t_end - 1, n_trans - 1), t_start - 1, -1):
                if p >= 0 and trans_to_script[p] is not None:
                    mapped_end = trans_to_script[p] + 1
                    break
            if mapped_end is None:
                # Fallback proportional estimate
                frac = t_end / max(1, n_trans)
                mapped_end = int(round(frac * n_script))
            new_s_end = max(s_cursor, min(n_script, mapped_end))

        span = script_words[s_cursor:new_s_end]
        if span:
            sc.narration_excerpt = " ".join(span)
            sc.start_word = span[0]
            sc.end_word = span[-1]
        elif cleaned_excerpts[idx]:
            sc.narration_excerpt = cleaned_excerpts[idx]
        s_cursor = new_s_end

    return scenes


def extract_script_person_names(script_text: str) -> List[str]:
    """Extracts likely real named people from the script text (for no-generated-face QC)."""
    names: Set[str] = set()
    if not script_text:
        return []

    for m in _PERSON_TITLE_RE.finditer(script_text):
        full = m.group(1).strip()
        if full:
            names.add(full)
            # Also add surname token if distinctive
            last = full.split()[-1].strip(",.;:")
            if len(last) >= 4 and last not in _GERMAN_STOP_CAPS:
                names.add(last)

    for m in _PERSON_CONTEXT_RE.finditer(script_text):
        pair = m.group(1).strip()
        parts = pair.split()
        if len(parts) == 2 and parts[0] not in _GERMAN_STOP_CAPS and parts[1] not in _GERMAN_STOP_CAPS:
            # Skip obvious geographic/scientific pairs
            low = pair.lower()
            if any(k in low for k in ("nationalpark", "baylisascaris", "deutschen", "jagdverband", "nordost", "südwest")):
                continue
            names.add(pair)
            if len(parts[1]) >= 4 and parts[1] not in _GERMAN_STOP_CAPS:
                names.add(parts[1])

    return sorted(names, key=len, reverse=True)


def check_and_sanitize_real_person_faces(
    scenes: List[VisualScene],
    script_text: str,
    sanitize: bool = True,
) -> List[str]:
    """
    Flags any visual description that depicts a generated face/portrait/close-up of a
    named real person from the script. When sanitize=True, rewrites the framing note
    to a safe distant/back-to-camera/hands/objects instruction.
    Returns list of flagged scene IDs.
    """
    person_names = extract_script_person_names(script_text)
    if not person_names:
        return []

    flagged_ids: List[str] = []
    for sc in scenes:
        blob = " ".join([
            sc.visual_description or "",
            sc.visual_idea or "",
            sc.prompt or "",
        ])
        blob_low = blob.lower()
        hit_person = next((p for p in person_names if p.lower() in blob_low), None)
        if not hit_person:
            continue
        has_face_word = any(ft in blob_low for ft in _FACE_TERMS)
        if not has_face_word:
            continue
        flagged_ids.append(sc.scene_id)
        if sanitize:
            safe_suffix = (
                " [NO GENERATED FACE of real named person: show distant figure, back to camera, "
                "silhouette, hands, or historical documents/objects only.]"
            )
            if sc.visual_description and "NO GENERATED FACE" not in sc.visual_description:
                sc.visual_description = re.sub(
                    r"\b(weathered face|face|portrait|headshot)\b",
                    "silhouette seen from behind",
                    sc.visual_description,
                    flags=re.IGNORECASE,
                ) + safe_suffix
            if sc.visual_idea and "NO GENERATED FACE" not in sc.visual_idea:
                sc.visual_idea = re.sub(
                    r"\b(weathered face|face|portrait|headshot)\b",
                    "distant back-to-camera figure",
                    sc.visual_idea,
                    flags=re.IGNORECASE,
                )
    return flagged_ids


def _normalize_figure_key(text: str) -> str:
    m = _NUM_TOKEN_RE.search(text or "")
    if not m:
        return ""
    raw = m.group(0).replace(" ", "").replace("\u00a0", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
        raw = raw.replace(".", "")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+", raw):
        raw = raw.replace(",", "")
    else:
        raw = raw.replace(",", ".")
    return raw


def enforce_no_repeated_counters(scenes: List[VisualScene], max_same_figure_type: int = 2) -> List[str]:
    """
    Ensures the exact same figure + visual_type appears at most `max_same_figure_type`
    times per film (prevents repeating '2 Millionen' data_card 3x).
    Returns list of downgraded scene IDs.
    """
    counts: Counter = Counter()
    downgraded: List[str] = []
    for sc in scenes:
        vt = (sc.visual_modality or "still_image").strip().lower()
        if vt not in _DATA_MAP_TYPES:
            continue
        fig = _normalize_figure_key(f"{getattr(sc, 'data_hint', '')} {sc.narration_excerpt}")
        if not fig:
            continue
        key = (vt, fig)
        counts[key] += 1
        if counts[key] > max_same_figure_type:
            sc.visual_modality = "still_image"
            sc.clip_spec = None
            downgraded.append(sc.scene_id)
    return downgraded


def enforce_still_cadence(
    scenes: List[VisualScene],
    max_avg_still_duration: float = 4.0,
    min_split_duration: float = 4.4,
) -> List[VisualScene]:
    """
    Splits the longest `still_image` beats until the average still duration is <= 4.0s.
    Never splits or drops typed data/map/motion clip scenes.
    Renumbers scene_id/index once if any split occurs.
    """
    if not scenes:
        return scenes

    def _avg_still(items: Sequence[VisualScene]) -> float:
        durs = [float(s.duration) for s in items if (s.visual_modality or "still_image").strip().lower() == "still_image"]
        return (sum(durs) / len(durs)) if durs else 0.0

    work = list(scenes)
    changed = False
    max_iters = 200
    iters = 0
    while _avg_still(work) > max_avg_still_duration and iters < max_iters:
        iters += 1
        still_indices = [
            i for i, s in enumerate(work)
            if (s.visual_modality or "still_image").strip().lower() == "still_image"
            and float(s.duration) >= min_split_duration
        ]
        if not still_indices:
            break
        longest_i = max(still_indices, key=lambda i: float(work[i].duration))
        sc = work[longest_i]
        mid_t = round(float(sc.start) + float(sc.duration) / 2.0, 2)
        words = (sc.narration_excerpt or "").split()
        mid_w = max(1, len(words) // 2) if len(words) >= 2 else len(words)
        text_a = " ".join(words[:mid_w]).strip()
        text_b = " ".join(words[mid_w:]).strip() if len(words) >= 2 else text_a

        first = sc.model_copy(
            update={
                "end": mid_t,
                "duration": round(max(1.5, mid_t - float(sc.start)), 2),
                "narration_excerpt": text_a,
                "end_word": text_a.split()[-1] if text_a.split() else sc.end_word,
            }
        )
        second = sc.model_copy(
            update={
                "start": mid_t,
                "duration": round(max(1.5, float(sc.end) - mid_t), 2),
                "narration_excerpt": text_b,
                "start_word": text_b.split()[0] if text_b.split() else sc.start_word,
                "visual_idea": f"Alternate framing: {sc.visual_idea}" if sc.visual_idea else "",
            }
        )
        work[longest_i : longest_i + 1] = [first, second]
        changed = True

    if changed:
        width = max(3, len(str(len(work))))
        for idx, s in enumerate(work, start=1):
            s.index = idx
            s.scene_id = str(idx).zfill(width)
    return work


def find_consecutive_similar_stills(scenes: List[VisualScene]) -> List[Tuple[str, str]]:
    """
    Returns pairs of consecutive `still_image` scenes whose subject+setting descriptions
    have high token overlap (Jaccard >= 0.50).
    """
    stop = {
        "a", "an", "the", "and", "or", "of", "in", "on", "at", "to", "for", "with", "by",
        "from", "is", "are", "was", "were", "under", "soft", "muted", "natural", "light",
        "photorealistic", "documentary", "shot", "view", "image", "still", "german",
        "overcast", "daylight", "shallow", "depth", "field",
    }
    pairs: List[Tuple[str, str]] = []
    prev_sc: Optional[VisualScene] = None
    prev_toks: Set[str] = set()
    for sc in scenes:
        vt = (sc.visual_modality or "still_image").strip().lower()
        if vt != "still_image":
            prev_sc = None
            prev_toks = set()
            continue
        blob = f"{sc.visual_subject} {sc.visual_idea} {sc.visual_description}".lower()
        toks = set(re.findall(r"[a-zäöüß0-9]{4,}", blob)) - stop
        if prev_sc and toks and prev_toks:
            union = len(toks | prev_toks)
            if union > 0 and (len(toks & prev_toks) / union) >= 0.50:
                pairs.append((prev_sc.scene_id, sc.scene_id))
        prev_sc = sc
        prev_toks = toks
    return pairs


def script_has_verifiable_number(text: str) -> bool:
    return bool(_NUM_TOKEN_RE.search(text or ""))
