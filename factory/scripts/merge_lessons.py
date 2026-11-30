#!/usr/bin/env python3
"""Merge the factory's own lesson cards into the app corpus as their own
"Conversation sentences" unit, without touching the HSK cards (a bare
`mandarin export` would overwrite the whole file). Idempotent: re-running
replaces the unit.

Reads factory lessons/structured/*.json (local, not in git) and
public/mandarin-source.json, appends the cards plus one unit, recomputes the
counts, and writes the corpus back.

Lesson ids and titles in the output are neutral (Conversation_01, "Lesson 1").
Card ids are NOT renamed: saved progress is keyed by card id, so they are still
hashed from the source lesson file name and keep their original prefix.

Usage (from factory/):
  uv run python scripts/merge_lessons.py
"""
from __future__ import annotations

import glob
import hashlib
import json
import re
from pathlib import Path

FACTORY_ROOT = Path(__file__).resolve().parent.parent
STRUCTURED = FACTORY_ROOT / "lessons" / "structured"
CORPUS_PATH = FACTORY_ROOT.parent / "public" / "mandarin-source.json"

UNIT_ID = "conversation"
UNIT_TITLE = "Conversation sentences"
LESSON_ID_PREFIX = "Conversation_"
# Earlier ids for this unit, removed on re-run so nothing is duplicated.
LEGACY_UNIT_IDS = {"preply"}
LEGACY_LESSON_PREFIX = "Ethan_"
# Kept as is so existing progress (keyed by card id) still matches.
CARD_ID_PREFIX = "preply-"

DATED = re.compile(r"[A-Za-z]+_(\d{6})(?:-(\d+))?$")


def sort_key(stem: str) -> str:
    m = DATED.match(stem)
    return (m.group(1) + (m.group(2) or "0")) if m else "000000"


def card_id(source_stem: str, prompt_en: str, answer_zh: str) -> str:
    digest = hashlib.sha1(f"{source_stem}\n{prompt_en}\n{answer_zh}".encode("utf-8")).hexdigest()
    return f"{CARD_ID_PREFIX}{digest[:12]}"


def neutral_lessons(stems: list[str]) -> dict[str, tuple[str, str]]:
    """Map each source stem (already in order) to (lesson id, title). An undated
    lesson is the character primer; dated lessons are numbered Lesson 1, 2, ..."""
    out: dict[str, tuple[str, str]] = {}
    dated = 0
    for order, stem in enumerate(stems, start=1):
        if DATED.match(stem):
            dated += 1
            title = f"Lesson {dated}"
        else:
            title = "Characters"
        out[stem] = (f"{LESSON_ID_PREFIX}{order:02d}", title)
    return out


def is_unit_card(card: dict) -> bool:
    lesson = str(card.get("lessonId", ""))
    return lesson.startswith(LESSON_ID_PREFIX) or lesson.startswith(LEGACY_LESSON_PREFIX)


def main() -> None:
    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    corpus["cards"] = [c for c in corpus.get("cards", []) if not is_unit_card(c)]
    corpus["units"] = [u for u in corpus.get("units", []) if u.get("id") not in LEGACY_UNIT_IDS | {UNIT_ID}]

    lessons = []
    for path in glob.glob(str(STRUCTURED / "*.json")):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        stem = data.get("lesson_id") or Path(path).stem
        cards = data.get("cards", [])
        if cards:
            lessons.append((stem, cards))
    lessons.sort(key=lambda item: sort_key(item[0]))
    names = neutral_lessons([stem for stem, _ in lessons])

    unit_lessons = []
    seen_ids: set[str] = set()
    added = 0
    for order, (stem, cards) in enumerate(lessons, start=1):
        lesson_id, title = names[stem]
        count = 0
        for card in cards:
            prompt_en = (card.get("prompt_en") or card.get("prompt") or "").strip()
            answer_zh = (card.get("answer_zh") or card.get("answer") or "").strip()
            pinyin = (card.get("pinyin") or "").strip()
            if not (prompt_en and answer_zh):
                continue
            cid = card_id(stem, prompt_en, answer_zh)
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            app_card = {"id": cid, "lessonId": lesson_id, "promptEn": prompt_en, "answerZh": answer_zh, "pinyin": pinyin}
            notes = (card.get("notes") or "").strip()
            if notes:
                app_card["notes"] = notes
            corpus["cards"].append(app_card)
            count += 1
            added += 1
        if count:
            unit_lessons.append({"id": lesson_id, "title": title, "order": order, "cardCount": count})

    corpus.setdefault("units", []).append({"id": UNIT_ID, "title": UNIT_TITLE, "order": 4, "lessons": unit_lessons})

    corpus["card_count"] = len(corpus["cards"])
    corpus["lesson_count"] = len({c["lessonId"] for c in corpus["cards"]})
    CORPUS_PATH.write_text(json.dumps(corpus, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"merged {added} cards across {len(unit_lessons)} lessons")
    print(f"corpus now: {corpus['card_count']} cards, {corpus['lesson_count']} lessons, {len(corpus['units'])} units")


if __name__ == "__main__":
    main()
