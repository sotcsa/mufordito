# mufordito

Regények, sci-fi, fantasy és felnőtt fikció **műfordítása** LLM-mel, [OpenRouter](https://openrouter.ai)en keresztül.
Nem mondatonkénti gépi fordítás: a modell bekezdéscsomagokat kap, az előző bekezdéseket (forrás + kész fordítás)
kontextusként, egy kötelező glosszáriumot a nevekhez/fogalmakhoz, és irodalmi stílusirányelveket.

## Mit tud

- **Bemenet:** EPUB, TXT, Markdown. **Kimenet:** EPUB (az eredeti szerkezet, CSS, képek megmaradnak), MD, TXT.
- **Inline formázás megőrzése:** dőlt, félkövér, sortörés (`*…*`, `**…**`, `<br>` jelölőkkel).
- **Glosszárium:** `glossary` paranccsal automatikusan kinyeri a szereplőket, helyeket, kitalált fogalmakat
  → `glossary.yaml`, amit átnézhetsz. Fordításkor csak az adott részletben előforduló tételek kerülnek a promptba.
- **Folytonosság:** a fejezeten belül sorban halad, az előző N bekezdés kontextusként megy.
- **Folytatható:** minden kész bekezdés SQLite-ba kerül (`<könyv>.mufordito/state.db`); megszakítás vagy hiba után
  újraindítva onnan folytatja. Ha a forrásszöveg változik, csak az a bekezdés fordul újra.
- **Robusztus:** számozott bekezdés-protokoll, validálás (hiányzó/összevont bekezdés, gyanúsan rövid fordítás),
  újrapróbálás, kisebb darabokra bontás, **fallback modellek** (pl. ha egy modell explicit jelenetnél megtagad).
- **Felnőtt tartalom:** `adult_content: true` mellett a prompt hű, cenzúrázatlan fordítást kér.
- **Opcionális lektori kör** (`review_pass: true`): a nyers fordítást az eredetivel összevetve csiszolja.
- **Költségkövetés** (OpenRouter `usage.cost`), előzetes becslés `--dry-run`-nal.
- Fejezetek párhuzamos fordítása (`workers`).

## Telepítés

```bash
cd mufordito
uv sync
cp config.example.yaml config.yaml
cp .env.example .env   # írd bele az OPENROUTER_API_KEY-t
```

## Használat

```bash
uv run mufordito info konyv.epub                       # fejezetek, méret, haladás
uv run mufordito glossary konyv.epub                   # glossary.yaml – utána nézd át!
uv run mufordito translate konyv.epub --dry-run        # becslés
uv run mufordito translate konyv.epub --chapters 1-2   # próbafordítás az első két fejezetre
uv run mufordito translate konyv.epub                  # teljes könyv → konyv.hu.epub
uv run mufordito translate konyv.epub --chapters 5 --force   # egy fejezet újrafordítása
uv run mufordito export konyv.epub -o konyv.hu.md      # kimenet a kész részekből
```

Ajánlott munkamenet: glosszárium → átnézés → 1-2 fejezet próbafordítás → stílusirányelvek/modell finomítása
(`--force`-szal újrafordítva) → teljes könyv.

## Konfiguráció

Lásd [config.example.yaml](config.example.yaml). A legfontosabbak:

| kulcs | jelentés |
|---|---|
| `model`, `fallback_models` | OpenRouter slugok; ellenőrizd az aktuálisakat a https://openrouter.ai/models oldalon |
| `genre`, `style_notes` | műfaj és stílusirányelvek (tegeződés, párbeszéd-tipográfia, hangnem) |
| `max_chunk_chars` | egy kérés forrásmérete; nagyobb = jobb kontextus, de több hibakockázat |
| `context_paragraphs` | előző bekezdések száma kontextusnak |
| `review_pass` | második, lektori kör (~2× költség, jobb minőség) |

A glosszárium tételei (`glossary.yaml`):

```yaml
terms:
  - source: Hari Seldon
    target: Hari Seldon
    type: név
    note: férfi, idős matematikus; mindenkit magáz
  - source: psychohistory
    target: pszichohistória
    always: true   # mindig a promptba kerül
```

## Korlátok

- EPUB-ban a képet is tartalmazó bekezdések, táblázatok és lábjegyzet-hivatkozások linkje nem fordul / egyszerűsödik.
- A TXT fejezetfelismerés heurisztikus („Chapter 1”, „1. fejezet”, római számok); Markdownban a `#`/`##` címsorok
  számítanak fejezetnek.
- A becslés durva; a tényleges költség a modell árától és a válaszok hosszától függ.

## Fejlesztés

```bash
uv run pytest -q
```
