"""Könyvek beolvasása (EPUB / TXT / MD) bekezdésekre bontva, és visszaírása.

Az inline formázást egyszerű jelölőkre alakítjuk, amit a modell megőriz:
    *dőlt*   **félkövér**   <br>  (sortörés bekezdésen belül)
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag

BLOCK_TAGS = [
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote",
    "dt", "dd", "td", "th", "caption", "figcaption", "div", "pre",
]
SKIP_INSIDE = {"img", "svg", "image", "math", "table", "script", "style"}
ITALIC = {"i", "em", "cite"}
BOLD = {"b", "strong"}


@dataclass
class Block:
    id: str
    text: str
    kind: str = "p"  # "p" vagy "h1".."h6"


@dataclass
class Chapter:
    id: str
    title: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def chars(self) -> int:
        return sum(len(b.text) for b in self.blocks)


@dataclass
class Book:
    path: Path
    fmt: str  # epub | txt | md
    title: str
    author: str
    chapters: list[Chapter]

    @property
    def chars(self) -> int:
        return sum(c.chars for c in self.chapters)


# --------------------------------------------------------------------------- #
# Inline jelölők <-> HTML
# --------------------------------------------------------------------------- #

def element_to_marked(el: Tag) -> str:
    def walk(node) -> str:
        if isinstance(node, NavigableString):
            if type(node).__name__ in ("Comment", "ProcessingInstruction", "Doctype"):
                return ""
            return str(node)
        if not isinstance(node, Tag):
            return ""
        name = node.name.split(":")[-1].lower()
        if name == "br":
            return "<br>"
        inner = "".join(walk(c) for c in node.children)
        if not inner.strip():
            return inner
        if name in ITALIC:
            return _wrap(inner, "*")
        if name in BOLD:
            return _wrap(inner, "**")
        return inner

    text = "".join(walk(c) for c in el.children)
    text = re.sub(r"[ \t\r\n ]+", " ", text)
    text = re.sub(r"\s*<br>\s*", "<br>", text)
    return text.strip()


def _wrap(inner: str, mark: str) -> str:
    # a szóközök kerüljenek a jelölőn kívülre: "*szó *" -> "*szó* "
    lead = inner[: len(inner) - len(inner.lstrip())]
    trail = inner[len(inner.rstrip()):]
    return f"{lead}{mark}{inner.strip()}{mark}{trail}"


_TOKEN = re.compile(r"(\*\*.+?\*\*|\*[^*]+?\*|<br\s*/?>)", re.S)


def fill_element(soup: BeautifulSoup, el: Tag, marked: str) -> None:
    """Az elem tartalmát lecseréli a jelölt szöveg alapján épített csomópontokra."""
    el.clear()
    for node in _marked_nodes(soup, marked):
        el.append(node)


def _marked_nodes(soup: BeautifulSoup, text: str) -> list:
    nodes = []
    for part in _TOKEN.split(text):
        if not part:
            continue
        if re.fullmatch(r"<br\s*/?>", part):
            nodes.append(soup.new_tag("br"))
        elif part.startswith("**") and part.endswith("**") and len(part) > 4:
            t = soup.new_tag("strong")
            for n in _marked_nodes(soup, part[2:-2]):
                t.append(n)
            nodes.append(t)
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            t = soup.new_tag("em")
            for n in _marked_nodes(soup, part[1:-1]):
                t.append(n)
            nodes.append(t)
        else:
            nodes.append(NavigableString(part))
    return nodes


def strip_marks(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text)
    return re.sub(r"\*{1,2}([^*]+?)\*{1,2}", r"\1", text)


# --------------------------------------------------------------------------- #
# EPUB
# --------------------------------------------------------------------------- #

def _opf_path(zf: zipfile.ZipFile) -> str:
    container = BeautifulSoup(zf.read("META-INF/container.xml"), "xml")
    return container.find("rootfile")["full-path"]


def _spine_docs(zf: zipfile.ZipFile) -> tuple[str, list[str], BeautifulSoup]:
    opf_path = _opf_path(zf)
    opf = BeautifulSoup(zf.read(opf_path), "xml")
    base = posixpath.dirname(opf_path)
    manifest = {
        it["id"]: (it["href"], it.get("media-type", ""))
        for it in opf.find("manifest").find_all("item")
    }
    docs = []
    for ref in opf.find("spine").find_all("itemref"):
        href, mtype = manifest.get(ref["idref"], (None, ""))
        if href and ("html" in mtype or href.endswith((".html", ".xhtml", ".htm"))):
            docs.append(posixpath.normpath(posixpath.join(base, href)))
    return opf_path, docs, opf


def _iter_blocks(soup: BeautifulSoup):
    """Levél blokkelemek dokumentumsorrendben, determinisztikusan."""
    body = soup.find("body") or soup
    for el in body.find_all(BLOCK_TAGS):
        if el.find(BLOCK_TAGS) is not None:
            continue  # nem levél: a gyerekei külön blokkok
        if el.find(SKIP_INSIDE) is not None or any(
            p.name in SKIP_INSIDE for p in el.parents if isinstance(p, Tag)
        ):
            continue
        text = element_to_marked(el)
        if not strip_marks(text).strip():
            continue
        yield el, text


def _parse_xhtml(data: bytes) -> BeautifulSoup:
    return BeautifulSoup(data, "xml")


def read_epub(path: Path) -> Book:
    with zipfile.ZipFile(path) as zf:
        _, docs, opf = _spine_docs(zf)
        title_el = opf.find("title")
        author_el = opf.find("creator")
        chapters: list[Chapter] = []
        for di, doc in enumerate(docs):
            soup = _parse_xhtml(zf.read(doc))
            blocks = []
            for bi, (el, text) in enumerate(_iter_blocks(soup)):
                kind = el.name if re.fullmatch(r"h[1-6]", el.name) else "p"
                blocks.append(Block(id=f"{di:04d}:{bi:05d}", text=text, kind=kind))
            if not blocks:
                continue
            heading = next((b for b in blocks if b.kind != "p"), None)
            title = strip_marks(heading.text) if heading else posixpath.basename(doc)
            chapters.append(Chapter(id=f"{di:04d}", title=title[:80], blocks=blocks))
    return Book(
        path=path,
        fmt="epub",
        title=title_el.get_text(strip=True) if title_el else path.stem,
        author=author_el.get_text(strip=True) if author_el else "",
        chapters=chapters,
    )


def write_epub(src: Path, out: Path, translations: dict[str, str], lang_code: str | None) -> None:
    with zipfile.ZipFile(src) as zin:
        opf_path, docs, _ = _spine_docs(zin)
        doc_index = {d: i for i, d in enumerate(docs)}
        with zipfile.ZipFile(out, "w") as zout:
            names = zin.namelist()
            if "mimetype" in names:  # az EPUB szabvány szerint első, tömörítetlen
                zout.writestr(zipfile.ZipInfo("mimetype"), zin.read("mimetype"),
                              compress_type=zipfile.ZIP_STORED)
            for info in zin.infolist():
                if info.filename == "mimetype":
                    continue
                data = zin.read(info.filename)
                if info.filename in doc_index:
                    data = _translate_doc(data, doc_index[info.filename], translations, lang_code)
                elif info.filename == opf_path and lang_code:
                    data = _set_opf_lang(data, lang_code)
                zout.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)


def _translate_doc(data: bytes, di: int, translations: dict[str, str], lang_code: str | None) -> bytes:
    soup = _parse_xhtml(data)
    changed = False
    for bi, (el, _) in enumerate(list(_iter_blocks(soup))):
        tr = translations.get(f"{di:04d}:{bi:05d}")
        if tr is not None:
            fill_element(soup, el, tr)
            changed = True
    if not changed:
        return data
    html = soup.find("html")
    if lang_code and html is not None:
        html["lang"] = lang_code
        html["xml:lang"] = lang_code
    return str(soup).encode("utf-8")


def _set_opf_lang(data: bytes, lang_code: str) -> bytes:
    text = data.decode("utf-8")
    return re.sub(r"(<dc:language[^>]*>)[^<]*(</dc:language>)", rf"\g<1>{lang_code}\g<2>", text).encode("utf-8")


# --------------------------------------------------------------------------- #
# TXT / Markdown
# --------------------------------------------------------------------------- #

CHAPTER_RE = re.compile(
    r"^\s*(chapter|part|book|prologue|epilogue|interlude|fejezet|rész|prológus|epilógus"
    r"|\d+\.\s*(fejezet|rész)|[IVXLC]+\.?)\b.{0,70}$",
    re.I,
)


def read_text(path: Path) -> Book:
    fmt = "md" if path.suffix.lower() in (".md", ".markdown") else "txt"
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    if len(paras) <= 1 and raw.count("\n") > 10:  # nincs üres sor: soronként bekezdés
        paras = [ln.strip() for ln in raw.split("\n") if ln.strip()]

    chapters: list[Chapter] = []
    current: Chapter | None = None

    def new_chapter(title: str) -> Chapter:
        ch = Chapter(id=f"{len(chapters):04d}", title=title[:80])
        chapters.append(ch)
        return ch

    for p in paras:
        kind = "p"
        text = p
        m = re.match(r"^(#{1,6})\s+(.*)$", p) if fmt == "md" else None
        if m:
            kind, text = f"h{len(m.group(1))}", m.group(2).strip()
        elif fmt == "txt" and "\n" not in p and CHAPTER_RE.match(p):
            kind = "h2"
        else:
            # tördelt sorok (pl. Gutenberg-szövegek) összefűzése egy bekezdéssé
            text = re.sub(r"\s*\n\s*", " ", p)
        if kind != "p" and (kind in ("h1", "h2") or current is None):
            current = new_chapter(strip_marks(text))
        elif current is None:
            current = new_chapter("Kezdet")
        current.blocks.append(Block(id=f"{current.id}:{len(current.blocks):05d}", text=text, kind=kind))

    return Book(path=path, fmt=fmt, title=path.stem, author="", chapters=chapters)


def write_text(book: Book, out: Path, translations: dict[str, str], as_markdown: bool) -> None:
    lines = []
    for ch in book.chapters:
        for b in ch.blocks:
            t = translations.get(b.id, b.text)
            if as_markdown:
                t = t.replace("<br>", "  \n")
                if b.kind != "p":
                    t = "#" * int(b.kind[1]) + " " + t
            else:
                t = strip_marks(t)
            lines.append(t)
    out.write_text("\n\n".join(lines) + "\n", encoding="utf-8")


def load_book(path: str | Path) -> Book:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".epub":
        return read_epub(path)
    if suffix in (".txt", ".md", ".markdown"):
        return read_text(path)
    raise ValueError(f"Nem támogatott formátum: {suffix} (epub, txt, md)")


def write_book(book: Book, out: Path, translations: dict[str, str], lang_code: str | None) -> None:
    suffix = out.suffix.lower()
    if suffix == ".epub":
        if book.fmt != "epub":
            raise ValueError("EPUB kimenet csak EPUB bemenetből készíthető; válassz .md vagy .txt kimenetet.")
        write_epub(book.path, out, translations, lang_code)
    elif suffix in (".md", ".markdown"):
        write_text(book, out, translations, as_markdown=True)
    else:
        write_text(book, out, translations, as_markdown=False)
