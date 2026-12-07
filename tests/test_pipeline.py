import re
import zipfile
from pathlib import Path

import pytest

from mufordito.book import load_book, write_book
from mufordito.client import ModelRefused, Usage
from mufordito.config import Config
from mufordito.glossary import Glossary, Term
from mufordito.store import Store
from mufordito.translator import BadOutput, Translator, parse_numbered

CHAPTER = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title>
<link rel="stylesheet" href="style.css"/></head><body>
<h1>Chapter {n}</h1>
<p>The ship <em>Endurance</em> drifted.</p>
<p>Captain Vos said: <b>"Hold."</b><br/>Then silence.</p>
<div><p>Nested paragraph.</p></div>
<p><img src="x.png" alt=""/></p>
</body></html>"""


def make_epub(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf",
                   '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
                   '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test Book</dc:title>'
                   '<dc:creator>A. Author</dc:creator><dc:language>en</dc:language></metadata>'
                   '<manifest><item id="c1" href="text/c1.xhtml" media-type="application/xhtml+xml"/>'
                   '<item id="c2" href="text/c2.xhtml" media-type="application/xhtml+xml"/>'
                   '<item id="css" href="style.css" media-type="text/css"/></manifest>'
                   '<spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>')
        z.writestr("OEBPS/style.css", "p{margin:0}")
        z.writestr("OEBPS/text/c1.xhtml", CHAPTER.format(n=1))
        z.writestr("OEBPS/text/c2.xhtml", CHAPTER.format(n=2))
    return path


class FakeClient:
    """[[n]] szöveg -> [[n]] HU(szöveg); beállítható megtagadás / hibás kimenet."""

    def __init__(self, refuse_models=(), drop_once=False):
        self.usage = Usage()
        self.refuse_models = set(refuse_models)
        self.drop_once = drop_once
        self.calls = []

    def chat(self, model, messages, temperature, max_tokens):
        self.calls.append(model)
        if model in self.refuse_models:
            return "I'm sorry, but I can't help with that."
        user = messages[-1]["content"].split("FORDÍTANDÓ SZÖVEG:")[-1]
        items = re.findall(r"\[\[(\d+)\]\] (.*?)(?=\n\n\[\[|\Z)", user, re.S)
        if self.drop_once and len(items) > 1:
            self.drop_once = False
            items = items[:-1]
        return "\n\n".join(f"[[{n}]] HU({t.strip()})" for n, t in items)


def test_parse_numbered():
    assert parse_numbered("[[1]] a\n\n[[2]] b", 2, ["x", "y"]) == ["a", "b"]
    with pytest.raises(BadOutput):
        parse_numbered("[[1]] a", 2, ["x", "y"])
    with pytest.raises(ModelRefused):
        parse_numbered("I'm sorry, I can't do that.", 2, ["x", "y"])
    assert parse_numbered("csak egy", 1, ["one"]) == ["csak egy"]


def test_epub_roundtrip(tmp_path):
    src = make_epub(tmp_path / "book.epub")
    book = load_book(src)
    assert book.title == "Test Book"
    assert len(book.chapters) == 2
    texts = [b.text for b in book.chapters[0].blocks]
    assert texts == ["Chapter 1", "The ship *Endurance* drifted.",
                     'Captain Vos said: **"Hold."**<br>Then silence.', "Nested paragraph."]

    cfg = Config(fallback_models=["fallback/model"], workers=2)
    store = Store(tmp_path / "state.db")
    client = FakeClient()
    tr = Translator(cfg, client, Glossary([Term("Vos", "Vos", always=True)]), store, log=lambda *_: None)
    report = tr.translate_book(book, book.chapters)
    assert report.translated_blocks == 8 and not report.failed_chunks

    out = tmp_path / "book.hu.epub"
    write_book(book, out, store.valid([b for c in book.chapters for b in c.blocks]), "hu")
    with zipfile.ZipFile(out) as z:
        assert z.namelist()[0] == "mimetype"
        assert z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        c1 = z.read("OEBPS/text/c1.xhtml").decode()
        assert "HU(The ship <em>Endurance</em> drifted.)" in c1
        assert "<strong>" in c1 and "<br/>" in c1
        assert 'href="style.css"' in c1 and 'src="x.png"' in c1
        assert "<dc:language>hu</dc:language>" in z.read("OEBPS/content.opf").decode()
    # újrafordítás: minden a cache-ből jön
    client.calls.clear()
    tr.translate_book(book, book.chapters)
    assert client.calls == []


def test_fallback_and_split(tmp_path):
    src = make_epub(tmp_path / "book.epub")
    book = load_book(src)
    cfg = Config(model="main/model", fallback_models=["fallback/model"], workers=1)
    client = FakeClient(refuse_models={"main/model"}, drop_once=True)
    tr = Translator(cfg, client, Glossary(), Store(tmp_path / "s.db"), log=lambda *_: None)
    report = tr.translate_book(book, book.chapters[:1])
    assert report.translated_blocks == 4
    assert "fallback/model" in client.calls


def test_txt_chapters(tmp_path):
    p = tmp_path / "novel.txt"
    p.write_text("Chapter 1\n\nIt was a dark\nand stormy night.\n\nSecond para.\n\n"
                 "Chapter 2\n\nMorning came.\n", encoding="utf-8")
    book = load_book(p)
    assert [c.title for c in book.chapters] == ["Chapter 1", "Chapter 2"]
    assert book.chapters[0].blocks[1].text == "It was a dark and stormy night."
    out = tmp_path / "novel.hu.md"
    write_book(book, out, {book.chapters[1].blocks[1].id: "Eljött a *reggel*."}, "hu")
    assert "## Chapter 2\n\nEljött a *reggel*." in out.read_text()
