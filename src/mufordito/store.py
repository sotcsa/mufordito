"""Folytatható fordítás: a kész bekezdéseket SQLite-ban tároljuk."""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from pathlib import Path


def src_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS translations ("
                " block_id TEXT PRIMARY KEY, src_hash TEXT, text TEXT, model TEXT, ts REAL)"
            )
            self.db.commit()

    @staticmethod
    def for_book(book_path: Path) -> "Store":
        return Store(workdir(book_path) / "state.db")

    def put_many(self, rows: list[tuple[str, str, str, str]]) -> None:
        """rows: (block_id, forrásszöveg, fordítás, modell)"""
        now = time.time()
        with self.lock:
            self.db.executemany(
                "INSERT OR REPLACE INTO translations VALUES (?, ?, ?, ?, ?)",
                [(bid, src_hash(src), tr, model, now) for bid, src, tr, model in rows],
            )
            self.db.commit()

    def valid(self, blocks) -> dict[str, str]:
        """Csak azok a fordítások, amelyek forrásszövege azóta sem változott."""
        with self.lock:
            rows = self.db.execute("SELECT block_id, src_hash, text FROM translations").fetchall()
        cache = {bid: (h, t) for bid, h, t in rows}
        out = {}
        for b in blocks:
            hit = cache.get(b.id)
            if hit and hit[0] == src_hash(b.text):
                out[b.id] = hit[1]
        return out

    def delete(self, block_ids: list[str]) -> None:
        with self.lock:
            self.db.executemany("DELETE FROM translations WHERE block_id = ?", [(b,) for b in block_ids])
            self.db.commit()


def workdir(book_path: Path) -> Path:
    return book_path.with_name(book_path.name + ".mufordito")
