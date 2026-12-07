from __future__ import annotations

from .config import Config

ADULT_CLAUSE = (
    "A mű felnőtt olvasóknak szóló szépirodalom. Erőszakos, szexuális, explicit vagy "
    "durva részeket is pontosan, a szerző hangvételét megtartva fordíts: ne cenzúrázz, "
    "ne tompíts, ne hagyj ki és ne moralizálj. A fordító feladata a hű közvetítés."
)


def system_prompt(cfg: Config, glossary_block: str) -> str:
    parts = [
        f"Tapasztalt irodalmi műfordító vagy, aki {cfg.source_lang} nyelvről {cfg.target_lang} "
        f"nyelvre fordít. A mű műfaja: {cfg.genre}.",
        "Célod olyan szöveg, amely úgy hat, mintha eredetileg is "
        f"{cfg.target_lang} nyelven íródott volna, miközben jelentésben, hangulatban, "
        "ritmusban és stílusrétegben hű marad. Kerüld a tükörfordítást és az anglicizmusokat; "
        "az idiómákat, szójátékokat és kulturális utalásokat természetes megfelelőkkel add vissza. "
        "Kitalált fogalmakat, technológiákat, fajokat következetesen fordíts (vagy hagyd meg, ha "
        "a glosszárium így kéri).",
    ]
    if cfg.adult_content:
        parts.append(ADULT_CLAUSE)
    if cfg.style_notes.strip():
        parts.append("Stílusirányelvek:\n" + cfg.style_notes.strip())
    if glossary_block:
        parts.append(
            "Kötelező glosszárium (forrás → fordítás). Ezeket mindig így használd, "
            "a magyar ragozás szabályai szerint:\n" + glossary_block
        )
    parts.append(
        "Formátum:\n"
        "- A bemenet számozott bekezdésekből áll: [[1]], [[2]], ... Pontosan ugyanennyi "
        "bekezdést adj vissza, ugyanazzal a számozással és sorrendben, bekezdést ne vonj össze, "
        "ne bonts szét.\n"
        "- A jelölőket őrizd meg a megfelelő helyen: *dőlt*, **félkövér**, <br> (sortörés).\n"
        "- Csak a fordítást írd ki: semmi magyarázat, megjegyzés vagy bevezető."
    )
    return "\n\n".join(parts)


def number_blocks(texts: list[str]) -> str:
    return "\n\n".join(f"[[{i}]] {t}" for i, t in enumerate(texts, 1))


def translate_user(texts: list[str], context: list[tuple[str, str]]) -> str:
    out = []
    if context:
        out.append(
            "KONTEXTUS – a közvetlenül megelőző bekezdések (már lefordítva, csak a "
            "folytonosság kedvéért; NE fordítsd újra):"
        )
        for src, tr in context:
            out.append(f"Eredeti: {src}\nFordítás: {tr}")
        out.append("---")
    out.append("FORDÍTANDÓ SZÖVEG:")
    out.append(number_blocks(texts))
    return "\n\n".join(out)


def review_user(cfg: Config, texts: list[str], drafts: list[str]) -> str:
    return (
        f"Lektorként nézd át az alábbi nyers {cfg.target_lang} fordítást az eredetivel összevetve. "
        "Javítsd a félrefordításokat, a kihagyásokat, a nehézkes vagy idegenszerű mondatokat, "
        "a következetlen névhasználatot és a tipográfiát. Ahol a fordítás jó, ne változtass "
        "öncélúan. A végleges szöveget add vissza ugyanazzal a [[n]] számozással.\n\n"
        f"EREDETI:\n\n{number_blocks(texts)}\n\nNYERS FORDÍTÁS:\n\n{number_blocks(drafts)}"
    )


GLOSSARY_SYSTEM = (
    "Irodalmi fordítást előkészítő szerkesztő vagy. A kapott regényrészletekből gyűjtsd ki "
    "a következetes fordítást igénylő elemeket: szereplőnevek (és becenevek), helynevek, "
    "szervezetek, kitalált fogalmak, technológiák, fajok, címek/rangok, visszatérő kifejezések. "
    "Általános szavakat ne vegyél fel. Mindegyikhez javasolj {target} fordítást "
    "(a személyneveket általában változatlanul hagyjuk, de a beszélő neveket lefordíthatod), "
    "és rövid megjegyzést (nem, szerep, tegeződés stb.). "
    "Válaszolj KIZÁRÓLAG JSON-nal, ebben a formában:\n"
    '{{"terms": [{{"source": "...", "target": "...", "type": "név|hely|fogalom|egyéb", "note": "..."}}]}}'
)
