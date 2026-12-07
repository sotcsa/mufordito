from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv
from tqdm import tqdm

from .book import Book, Chapter, load_book, write_book
from .config import Config
from .glossary import Glossary, build_glossary
from .store import Store, workdir


def parse_range(spec: str | None, total: int) -> list[int]:
    """'1-3,7' -> [0,1,2,6] (1-alapú, a `info` parancs számozása szerint)."""
    if not spec:
        return list(range(total))
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a) - 1, int(b or total)))
        elif part:
            out.add(int(part) - 1)
    return sorted(i for i in out if 0 <= i < total)


def select(book: Book, spec: str | None) -> list[Chapter]:
    return [book.chapters[i] for i in parse_range(spec, len(book.chapters))]


def default_out(book: Book, cfg: Config) -> Path:
    code = cfg.target_lang_code or "forditas"
    return book.path.with_name(f"{book.path.stem}.{code}{book.path.suffix}")


def cmd_info(args, cfg: Config) -> None:
    book = load_book(args.book)
    store = Store.for_book(book.path)
    print(f"{book.title} – {book.author}  ({book.fmt}, {book.chars:,} karakter)\n")
    total_done = 0
    for i, ch in enumerate(book.chapters, 1):
        done = store.valid(ch.blocks)
        dchars = sum(len(b.text) for b in ch.blocks if b.id in done)
        total_done += dchars
        pct = 100 * dchars / ch.chars if ch.chars else 100
        print(f"{i:>4}. {ch.title[:60]:<60} {ch.chars:>8,} kar.  {pct:5.1f}%")
    print(f"\nKész: {100 * total_done / max(1, book.chars):.1f}%   munkakönyvtár: {workdir(book.path)}")


def cmd_glossary(args, cfg: Config) -> None:
    from .client import LLMClient

    book = load_book(args.book)
    glossary = Glossary.load(cfg.glossary_path)
    client = LLMClient(cfg.request_timeout, cfg.max_retries)
    print(f"Glosszárium-kinyerés ({cfg.glossary_model or cfg.model}), max. {args.max_chars:,} karakter mintából…")
    added = build_glossary(book, cfg, client, glossary, max_chars=args.max_chars)
    glossary.save(cfg.glossary_path)
    print(f"+{added} új tétel → {cfg.glossary_path} (összesen {len(glossary.terms)}). "
          f"Költség: ${client.usage.cost:.4f}")
    print("Nézd át és javítsd a fájlt fordítás előtt!")


def cmd_translate(args, cfg: Config) -> None:
    from .client import LLMClient
    from .translator import Translator, estimate

    book = load_book(args.book)
    chapters = select(book, args.chapters)
    store = Store.for_book(book.path)
    if args.force:
        store.delete([b.id for ch in chapters for b in ch.blocks])

    est = estimate(book, chapters, cfg)
    already = store.valid([b for ch in chapters for b in ch.blocks])
    print(f"Modell: {cfg.model}  (fallback: {', '.join(cfg.fallback_models) or '–'})")
    for k, v in est.items():
        print(f"  {k}: {v:,}" if isinstance(v, int) else f"  {k}: {v}")
    if already:
        print(f"  már lefordítva (cache): {len(already)} bekezdés")
    if args.dry_run:
        return
    if not args.yes and sys.stdin.isatty():
        if input("Indulhat? [i/N] ").strip().lower() not in ("i", "igen", "y", "yes"):
            return

    glossary = Glossary.load(cfg.glossary_path)
    if not glossary.terms:
        print("Figyelem: üres glosszárium – javasolt előbb: mufordito glossary <könyv>")
    client = LLMClient(cfg.request_timeout, cfg.max_retries)
    todo_chars = sum(len(b.text) for ch in chapters for b in ch.blocks if b.id not in already)
    bar = tqdm(total=todo_chars, unit="kar", unit_scale=True, desc="Fordítás")

    def progress(n: int) -> None:
        bar.update(n)
        bar.set_postfix_str(f"${client.usage.cost:.3f}")

    tr = Translator(cfg, client, glossary, store, log=bar.write)
    try:
        report = tr.translate_book(book, chapters, on_progress=progress)
    except KeyboardInterrupt:
        bar.close()
        print("\nMegszakítva – a kész részek mentve, újraindítással folytatható.")
        return
    bar.close()
    u = client.usage
    print(f"\nKész: {report.translated_blocks} bekezdés, {u.requests} kérés, "
          f"{u.prompt_tokens:,} + {u.completion_tokens:,} token, ${u.cost:.4f}")
    if report.failed_chunks:
        print(f"Sikertelen részek ({len(report.failed_chunks)}) – újrafuttatáskor újra próbálja:")
        for f in report.failed_chunks:
            print("  -", f)
    export(book, cfg, Path(args.output) if args.output else default_out(book, cfg), store)


def export(book: Book, cfg: Config, out: Path, store: Store) -> None:
    translations = store.valid([b for ch in book.chapters for b in ch.blocks])
    write_book(book, out, translations, cfg.target_lang_code)
    total = sum(len(ch.blocks) for ch in book.chapters)
    print(f"Kimenet: {out}  ({len(translations)}/{total} bekezdés lefordítva, a többi eredeti nyelven)")


def cmd_export(args, cfg: Config) -> None:
    book = load_book(args.book)
    export(book, cfg, Path(args.output) if args.output else default_out(book, cfg), Store.for_book(book.path))


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    p = argparse.ArgumentParser(prog="mufordito", description="Könyvek műfordítása LLM-mel (OpenRouter).")
    p.add_argument("-c", "--config", help="konfigurációs fájl (alapértelmezés: ./config.yaml)")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("info", parents=[common], help="fejezetek listája és haladás")
    s.add_argument("book")
    s.set_defaults(func=cmd_info)

    s = sub.add_parser("glossary", parents=[common], help="nevek/fogalmak kinyerése glossary.yaml-ba")
    s.add_argument("book")
    s.add_argument("--max-chars", type=int, default=200_000, help="ennyi karakternyi mintát elemez")
    s.set_defaults(func=cmd_glossary)

    s = sub.add_parser("translate", parents=[common], help="fordítás (folytatható) és kimenet írása")
    s.add_argument("book")
    s.add_argument("-o", "--output", help="kimeneti fájl (.epub/.md/.txt)")
    s.add_argument("--chapters", help="pl. 1-3,7 (az `info` számozása szerint)")
    s.add_argument("--force", action="store_true", help="a kiválasztott fejezetek újrafordítása")
    s.add_argument("--dry-run", action="store_true", help="csak becslés, API-hívás nélkül")
    s.add_argument("-y", "--yes", action="store_true", help="ne kérdezzen rá indulás előtt")
    s.set_defaults(func=cmd_translate)

    s = sub.add_parser("export", parents=[common], help="kimenet írása a már kész fordításokból")
    s.add_argument("book")
    s.add_argument("-o", "--output")
    s.set_defaults(func=cmd_export)

    args = p.parse_args(argv)
    cfg = Config.load(args.config)
    try:
        args.func(args, cfg)
    except (RuntimeError, ValueError, FileNotFoundError) as e:
        sys.exit(f"Hiba: {e}")
