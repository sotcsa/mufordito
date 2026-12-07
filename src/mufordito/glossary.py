"""Glosszárium: szereplőnevek, helyek, kitalált fogalmak következetes fordítása."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from .book import Book, strip_marks
from .client import LLMClient, ModelRefused
from .config import Config
from .prompts import GLOSSARY_SYSTEM


@dataclass
class Term:
    source: str
    target: str
    type: str = ""
    note: str = ""
    always: bool = False  # mindig kerüljön a promptba, akkor is, ha nem szerepel a részletben


class Glossary:
    def __init__(self, terms: list[Term] | None = None):
        self.terms = terms or []

    @classmethod
    def load(cls, path: str | Path) -> "Glossary":
        p = Path(path)
        if not p.exists():
            return cls()
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        terms = [Term(**{k: v for k, v in t.items() if k in Term.__dataclass_fields__})
                 for t in data.get("terms", []) if t.get("source")]
        return cls(terms)

    def save(self, path: str | Path) -> None:
        data = {"terms": [{k: v for k, v in asdict(t).items() if v not in ("", False)} for t in self.terms]}
        Path(path).write_text(
            "# Szerkeszd nyugodtan: a fordítás ezeket a megfeleltetéseket kötelezően használja.\n"
            + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120),
            encoding="utf-8",
        )

    def merge(self, new: list[Term]) -> int:
        known = {t.source.casefold() for t in self.terms}
        added = 0
        for t in new:
            if t.source.casefold() not in known and t.target:
                self.terms.append(t)
                known.add(t.source.casefold())
                added += 1
        return added

    def relevant_block(self, text: str) -> str:
        """Csak az adott szövegrészben előforduló (vagy 'always') tételek – rövidebb prompt."""
        low = text.casefold()
        lines = []
        for t in self.terms:
            if t.always or t.source.casefold() in low:
                line = f"- {t.source} → {t.target}"
                if t.note:
                    line += f"  ({t.note})"
                lines.append(line)
        return "\n".join(lines)


def _sample_segments(book: Book, max_chars: int, segment_chars: int) -> list[str]:
    paras = [strip_marks(b.text) for ch in book.chapters for b in ch.blocks]
    segments, cur, size = [], [], 0
    for p in paras:
        cur.append(p)
        size += len(p)
        if size >= segment_chars:
            segments.append("\n\n".join(cur))
            cur, size = [], 0
    if cur:
        segments.append("\n\n".join(cur))
    budget = max(1, max_chars // segment_chars)
    if len(segments) <= budget:
        return segments
    step = len(segments) / budget  # egyenletesen szétszórt minták a teljes könyvből
    return [segments[int(i * step)] for i in range(budget)]


def _parse_terms(text: str) -> list[Term]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    out = []
    for t in data.get("terms", []):
        if isinstance(t, dict) and t.get("source") and t.get("target"):
            out.append(Term(source=str(t["source"]).strip(), target=str(t["target"]).strip(),
                            type=str(t.get("type", "")), note=str(t.get("note", ""))))
    return out


def build_glossary(book: Book, cfg: Config, client: LLMClient, glossary: Glossary,
                   max_chars: int = 200_000, segment_chars: int = 15_000, log=print) -> int:
    model = cfg.glossary_model or cfg.model
    system = GLOSSARY_SYSTEM.format(target=cfg.target_lang)
    segments = _sample_segments(book, max_chars, segment_chars)
    total = 0
    for i, seg in enumerate(segments, 1):
        existing = ", ".join(t.source for t in glossary.terms[:300])
        user = (f"Már ismert tételek (ezeket ne ismételd): {existing or '–'}\n\n"
                f"RÉSZLET:\n\n{seg}")
        try:
            resp = client.chat(model, [{"role": "system", "content": system},
                                       {"role": "user", "content": user}],
                               temperature=0.2, max_tokens=4000)
        except ModelRefused as e:
            log(f"  [{i}/{len(segments)}] hiba: {e}")
            continue
        added = glossary.merge(_parse_terms(resp))
        total += added
        log(f"  [{i}/{len(segments)}] +{added} tétel")
    return total
