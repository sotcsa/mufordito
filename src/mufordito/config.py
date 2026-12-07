from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml


@dataclass
class Config:
    model: str = "anthropic/claude-sonnet-5.5"
    fallback_models: list[str] = field(default_factory=list)
    glossary_model: str | None = None

    source_lang: str = "angol"
    target_lang: str = "magyar"
    target_lang_code: str | None = "hu"
    genre: str = "regény"
    style_notes: str = ""
    adult_content: bool = True

    temperature: float = 0.4
    max_tokens: int = 8000
    review_pass: bool = False

    max_chunk_chars: int = 6000
    context_paragraphs: int = 4
    max_retries: int = 4
    workers: int = 3
    request_timeout: int = 300

    glossary_path: str = "glossary.yaml"

    @property
    def models(self) -> list[str]:
        return [self.model, *[m for m in self.fallback_models if m != self.model]]

    @classmethod
    def load(cls, path: str | Path | None) -> "Config":
        if path is None:
            for candidate in ("config.yaml", "config.yml"):
                if Path(candidate).exists():
                    path = candidate
                    break
        if path is None:
            return cls()
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"Ismeretlen konfigurációs kulcs(ok): {', '.join(sorted(unknown))}")
        return cls(**data)
