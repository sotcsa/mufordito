"""A fordítómotor: darabolás, kontextus, validálás, fallback, lektori kör."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from .book import Block, Book, Chapter, strip_marks
from .client import LLMClient, ModelRefused
from .config import Config
from .glossary import Glossary
from .prompts import review_user, system_prompt, translate_user
from .store import Store

MARKER = re.compile(r"\[\[(\d+)\]\][ \t]*")
REFUSAL = re.compile(
    r"(I can(?:'|no)t|I'm (?:sorry|unable|not able)|I am unable|I won't|cannot (?:help|assist|translate)"
    r"|as an AI|nem tudok segíteni|nem fordíthatom|sajnálom, de)",
    re.I,
)


class BadOutput(Exception):
    pass


@dataclass
class Report:
    translated_blocks: int = 0
    failed_chunks: list[str] = field(default_factory=list)


def make_chunks(blocks: list[Block], max_chars: int) -> list[list[Block]]:
    chunks, cur, size = [], [], 0
    for b in blocks:
        if cur and size + len(b.text) > max_chars:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(b)
        size += len(b.text)
    if cur:
        chunks.append(cur)
    return chunks


def parse_numbered(text: str, n: int, sources: list[str]) -> list[str]:
    text = text.strip()
    text = re.sub(r"^```\w*\n|\n```$", "", text)  # néha kódblokkba csomagolja
    parts = MARKER.split(text)
    if len(parts) < 3:
        if n == 1 and text and not REFUSAL.search(text[:300]):
            out = [text]
        elif REFUSAL.search(text[:300]):
            raise ModelRefused("megtagadás: " + text[:200])
        else:
            raise BadOutput("nincs [[n]] számozás a válaszban")
    else:
        found: dict[int, str] = {}
        for num, body in zip(parts[1::2], parts[2::2]):
            found[int(num)] = body.strip()
        missing = [i for i in range(1, n + 1) if not found.get(i)]
        if missing:
            raise BadOutput(f"hiányzó bekezdések: {missing[:10]}")
        out = [found[i] for i in range(1, n + 1)]
    for src, tr in zip(sources, out):
        # durva kihagyás / összefoglalás gyanúja
        if len(src) > 300 and len(tr) < 0.35 * len(src):
            raise BadOutput("gyanúsan rövid fordítás (kihagyás?)")
    # a modell néha a bekezdésen belül valódi sortörést tesz – egységesítjük
    return [re.sub(r"\s*\n\s*", "<br>", t) for t in out]


class Translator:
    def __init__(self, cfg: Config, client: LLMClient, glossary: Glossary, store: Store, log=print):
        self.cfg = cfg
        self.client = client
        self.glossary = glossary
        self.store = store
        self.log = log

    # ------------------------------------------------------------------ #
    def translate_book(self, book: Book, chapters: list[Chapter], on_progress=None) -> Report:
        report = Report()
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.workers)) as pool:
            futures = {pool.submit(self.translate_chapter, ch, report, on_progress): ch for ch in chapters}
            for fut in as_completed(futures):
                fut.result()
        return report

    def translate_chapter(self, ch: Chapter, report: Report, on_progress=None) -> None:
        done = self.store.valid(ch.blocks)
        pending: list[Block] = []
        i = 0
        # egy fejezeten belül sorban haladunk, hogy az előző rész kontextusként szolgáljon
        while i < len(ch.blocks):
            b = ch.blocks[i]
            if b.id in done:
                i += 1
                continue
            start = i
            size = 0
            pending = []
            while i < len(ch.blocks) and ch.blocks[i].id not in done:
                if pending and size + len(ch.blocks[i].text) > self.cfg.max_chunk_chars:
                    break
                pending.append(ch.blocks[i])
                size += len(ch.blocks[i].text)
                i += 1
            context = self._context(ch.blocks[:start], done)
            try:
                results = self.translate_chunk(pending, context)
            except (ModelRefused, BadOutput) as e:
                msg = f"{ch.title} [{pending[0].id}–{pending[-1].id}]: {e}"
                self.log(f"  ✗ {msg}")
                report.failed_chunks.append(msg)
                if on_progress:
                    on_progress(size)
                continue
            for blk, tr in zip(pending, results):
                done[blk.id] = tr
            report.translated_blocks += len(pending)
            if on_progress:
                on_progress(size)

    def _context(self, previous: list[Block], done: dict[str, str]) -> list[tuple[str, str]]:
        ctx = []
        for b in reversed(previous):
            if len(ctx) >= self.cfg.context_paragraphs:
                break
            if b.id in done:
                ctx.append((b.text, done[b.id]))
        return list(reversed(ctx))

    # ------------------------------------------------------------------ #
    def translate_chunk(self, blocks: list[Block], context: list[tuple[str, str]]) -> list[str]:
        texts = [b.text for b in blocks]
        errors = []
        for model in self.cfg.models:
            for attempt in range(2):
                try:
                    out = self._call(model, texts, context)
                    self.store.put_many([(b.id, b.text, t, model) for b, t in zip(blocks, out)])
                    return out
                except BadOutput as e:
                    errors.append(f"{model}: {e}")
                    continue  # ugyanazzal a modellel még egyszer
                except ModelRefused as e:
                    errors.append(str(e))
                    break  # következő modell
        if len(blocks) > 1:
            # kisebb darabokban gyakran sikerül (pl. csak egy bekezdés „kényes” vagy túl hosszú a válasz)
            mid = len(blocks) // 2
            first = self.translate_chunk(blocks[:mid], context)
            ctx2 = (context + list(zip(texts[:mid], first)))[-self.cfg.context_paragraphs:]
            return first + self.translate_chunk(blocks[mid:], ctx2)
        raise ModelRefused("; ".join(errors[-3:]))

    def _call(self, model: str, texts: list[str], context: list[tuple[str, str]]) -> list[str]:
        haystack = " ".join(texts) + " " + " ".join(s for s, _ in context)
        system = system_prompt(self.cfg, self.glossary.relevant_block(haystack))
        resp = self.client.chat(
            model,
            [{"role": "system", "content": system},
             {"role": "user", "content": translate_user(texts, context)}],
            temperature=self.cfg.temperature,
            max_tokens=self.cfg.max_tokens,
        )
        out = parse_numbered(resp, len(texts), texts)
        if self.cfg.review_pass:
            try:
                resp2 = self.client.chat(
                    model,
                    [{"role": "system", "content": system},
                     {"role": "user", "content": review_user(self.cfg, texts, out)}],
                    temperature=max(0.2, self.cfg.temperature - 0.2),
                    max_tokens=self.cfg.max_tokens,
                )
                out = parse_numbered(resp2, len(texts), texts)
            except (BadOutput, ModelRefused) as e:
                self.log(f"  ! lektori kör kihagyva ({e}); a nyers fordítás marad")
        return out


def estimate(book: Book, chapters: list[Chapter], cfg: Config) -> dict:
    chars = sum(c.chars for c in chapters)
    blocks = [b for c in chapters for b in c.blocks]
    chunks = sum(len(make_chunks(c.blocks, cfg.max_chunk_chars)) for c in chapters)
    # durva becslés: ~3.5 karakter/token angolra, kimenet hasonló méretű, + prompt és kontextus
    src_tokens = chars / 3.5
    overhead = chunks * 900  # rendszerprompt + glosszárium + kontextus
    in_tokens = src_tokens + overhead
    out_tokens = src_tokens * 1.25  # a magyar tokenizálás drágább
    if cfg.review_pass:  # lektori kör: forrás + nyers fordítás be, végleges ki
        in_tokens += in_tokens + out_tokens
        out_tokens *= 2
    return {
        "fejezetek": len(chapters),
        "bekezdések": len(blocks),
        "karakterek": chars,
        "kérések (kb.)": chunks * (2 if cfg.review_pass else 1),
        "bemeneti tokenek (kb.)": int(in_tokens),
        "kimeneti tokenek (kb.)": int(out_tokens),
    }


__all__ = ["Translator", "Report", "estimate", "make_chunks", "parse_numbered", "strip_marks"]
