# EduLens Student Living Profile API

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)
![SQLAlchemy 2.0](https://img.shields.io/badge/SQLAlchemy-2.0-D71F00)
![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-E92063)
![SQLite](https://img.shields.io/badge/SQLite-WAL%20Mode-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/pytest-22%20passed-2EA44F)

> **"Google Maps for student journeys"** — A focused REST API that turns short, natural-language student notes into a structured, living profile (**skills**, **interests**, **experiences**, and **career goals**) without losing history or creating duplicates.

Built for the **EduLens Founding Internship Program – Backend Engineer Intern** assessment.
Runs **100% offline with zero paid API keys** out of the box, with optional **Google Gemini** extraction.

---

## Example: Natural-Language Note → Living Profile

**Input (`POST /students/stu_001/updates`):**
```text
"I dropped biology club, built a Discord bot in TypeScript, and now want a remote backend internship."
```

**What the API does atomically:**
| Category | Action | Result |
|---|---|---|
| Skill | `added` | `TypeScript` *(deduplicated case-insensitively)* |
| Interest | `removed` | `Biology Club` *(soft-deactivated, history preserved)* |
| Experience | `added` | `Built a Discord bot in TypeScript` |
| Goal | `removed` → `added` | Old goal deactivated → `Remote backend internship` active |
| Audit log | recorded | Every change linked to the original note & UTC timestamp |

---

## Quickstart (60 Seconds, No API Key Needed)

### 1. Clone & create a virtual environment

**Windows (PowerShell):**
```powershell
# Use "py -3.12" if "python" opens the Microsoft Store stub
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### 2. Start the server

```bash
uvicorn app.main:app --reload
```
*(Or on Windows without activating `.venv`: `py -3.12 -m uvicorn app.main:app --reload`)*

### 3. Open interactive docs

- **Swagger UI:** http://127.0.0.1:8000/docs
- **API Base URL:** http://127.0.0.1:8000

> Leave `GEMINI_API_KEY=` blank in `.env` to run offline using the built-in rule-based extractor.

---

## Architecture & Request Flow

```mermaid
flowchart LR
    A["Client / Swagger UI"] --> B["FastAPI Routes\n(students.py)"]
    B --> C["Pydantic v2\nInput Validation"]
    C --> D["Profile Service\n(profile_service.py)"]
    D -->|"1. Short read:\nSHA-256 note check"| DB[("SQLite\nWAL + Foreign Keys")]
    D -->|"2. Extract OUTSIDE\nDB write lock"| E{"Extractor"}
    E -->|"API key set"| G["Gemini REST API\n(httpx + timeout)"]
    E -->|"No key / offline"| R["Rule-Based\nExtractor"]
    G --> V["Strict Schema +\nSemantic Guards"]
    R --> V
    V -->|"3. Single atomic\nDB transaction"| DB
```

**Why this flow matters:**
1. **No DB locks during network calls** — the short duplicate-note read closes (`db.rollback()`) before calling Gemini.
2. **All-or-nothing writes** — invalid AI output or semantic safety failures abort with `502` before touching the database.
3. **Safe concurrency** — SQLite WAL mode, `busy_timeout = 5000`, and bounded retries handle simultaneous updates cleanly.

---

## API Reference (Exactly 2 Business Endpoints)

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/students/{student_id}/updates` | Submit a natural-language note, auto-create student if missing, update profile atomically |
| `GET` | `/students/{student_id}/profile` | Read active profile + recent change history (`?history_limit=20`, range `1–100`) |

### `POST /students/{student_id}/updates`

<details open>
<summary><b>curl (macOS / Linux / Git Bash)</b></summary>

```bash
curl -X POST "http://127.0.0.1:8000/students/stu_001/updates" \
  -H "Content-Type: application/json" \
  -d '{"note": "I learned Python and built a chatbot using FastAPI."}'
```
</details>

<details>
<summary><b>PowerShell (Windows)</b></summary>

```powershell
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/students/stu_001/updates" `
  -ContentType "application/json" `
  -Body '{"note": "I learned Python and built a chatbot using FastAPI."}' | ConvertTo-Json -Depth 5
```
</details>

**Response (`200 OK`):**
```json
{
  "student_id": "stu_001",
  "student_created": true,
  "note_id": 1,
  "duplicate_note": false,
  "extractor_used": "rules",
  "changes_applied": [
    { "category": "skill", "action": "added", "previous_value": null, "new_value": "Python" },
    { "category": "skill", "action": "added", "previous_value": null, "new_value": "FastAPI" },
    { "category": "experience", "action": "added", "previous_value": null, "new_value": "Built a chatbot using FastAPI" }
  ],
  "skipped_operations": [],
  "message": "Applied 3 profile change(s)."
}
```
> Submitting the same note again returns `200 OK` with `"duplicate_note": true` and `"changes_applied": []` (idempotent retry safety).

---

### `GET /students/{student_id}/profile`

```bash
curl "http://127.0.0.1:8000/students/stu_001/profile?history_limit=20"
```

**Response (`200 OK`):**
```json
{
  "student_id": "stu_001",
  "skills": [
    { "value": "Python", "created_at": "2026-12-29T04:15:00.123456+00:00", "updated_at": "2026-12-29T04:15:00.123456+00:00" },
    { "value": "FastAPI", "created_at": "2026-12-29T04:15:00.124100+00:00", "updated_at": "2026-12-29T04:15:00.124100+00:00" }
  ],
  "interests": [],
  "experiences": [
    { "value": "Built a chatbot using FastAPI", "created_at": "2026-12-29T04:15:00.124100+00:00", "updated_at": "2026-12-29T04:15:00.124100+00:00" }
  ],
  "goals": [],
  "recent_changes": [
    {
      "id": 3,
      "category": "experience",
      "action": "added",
      "previous_value": null,
      "new_value": "Built a chatbot using FastAPI",
      "previous_active": null,
      "new_active": true,
      "note_id": 1,
      "source_note": "I learned Python and built a chatbot using FastAPI.",
      "created_at": "2026-12-29T04:15:00.124500+00:00"
    }
  ],
  "created_at": "2026-12-29T04:15:00.120000+00:00",
  "updated_at": "2026-12-29T04:15:00.120000+00:00"
}
```

### Error Responses

| Status | Meaning |
|---|---|
| `400` | Malformed JSON request body |
| `404` | Student not found (`GET /profile`) |
| `409` | Concurrent SQLite write conflict after bounded retries |
| `422` | Empty/whitespace note, note > 2,000 chars, extra fields, or invalid student ID |
| `502` | Invalid AI JSON, disallowed operation, or suspicious destructive op blocked by semantic guard |
| `503` | Gemini API unavailable or returned an HTTP error |
| `504` | Gemini API request timed out |
| `500` | Unexpected database error (rolled back atomically) |

---

## Database Design

```mermaid
erDiagram
    students ||--o{ student_notes : "writes"
    students ||--o{ profile_items : "owns"
    students ||--o{ profile_changes : "tracks"
    student_notes ||--o{ profile_changes : "triggers"
    profile_items ||--o{ profile_changes : "logs"

    students {
        string id PK
        datetime created_at
        datetime updated_at
    }
    student_notes {
        int id PK
        string student_id FK
        text raw_text
        string content_hash
        string extractor_used
        datetime created_at
    }
    profile_items {
        int id PK
        string student_id FK
        string category
        string value
        string normalized_value
        bool is_active
        datetime created_at
        datetime updated_at
    }
    profile_changes {
        int id PK
        string student_id FK
        int note_id FK
        int profile_item_id FK
        string action
        string previous_value
        string new_value
        bool previous_active
        bool new_active
        datetime created_at
    }
```

**Key constraints & guarantees:**
- `student_notes`: `UNIQUE (student_id, content_hash)` prevents duplicate notes atomically.
- `profile_items`: `UNIQUE (student_id, category, normalized_value)` prevents casing/whitespace duplicates; `CHECK` enforces valid categories (`skill`, `interest`, `experience`, `goal`).
- `profile_changes`: Append-only log (`added`, `removed`, `reactivated`) indexed by `(student_id, created_at)`.
- Timestamps: Custom SQLAlchemy `UTCDateTime` `TypeDecorator` guarantees explicit `+00:00` UTC ISO-8601 output even on SQLite.

**Why all 4 tables?**
- `students` anchors foreign keys and cleanly separates `200 OK` vs `404 Not Found` (even for no-op notes).
- `student_notes` avoids duplicating raw note text across every change row and enforces note deduplication.
- `profile_items` gives fast reads of active state + DB-level uniqueness constraints.
- `profile_changes` preserves complete history of *what* changed, *when*, and *which note* caused it.

---

## Configuration & Gemini Mode

Copy `.env.example` → `.env` (never commit `.env` or place real keys in `.env.example`).

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./edulens.db` | SQLAlchemy database URL |
| `EXTRACTOR_MODE` | `auto` | `auto` (Gemini if key set, else rules), `gemini`, or `rules` |
| `GEMINI_API_KEY` | *(empty)* | Optional Gemini API key (stored **only** in local `.env`) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Active Gemini model (`gemini-2.0-flash` is EOL; `gemini-2.5-flash` is deprecated) |
| `GEMINI_TIMEOUT_SECONDS` | `10.0` | HTTP timeout for Gemini requests |
| `MAX_NOTE_LENGTH` | `2000` | Max stripped note length (~300–350 words) |
| `MAX_RAW_NOTE_LENGTH` | `4000` | Max raw payload length before stripping |

**Enable Gemini (optional):**
```env
EXTRACTOR_MODE=gemini
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```

---

## Project Structure

```text
edulens/
├── app/
│   ├── main.py                  # FastAPI entrypoint, lifespan init, JSON/422 error handler
│   ├── config.py                # Environment settings loader
│   ├── database.py              # Engine, SQLite WAL/FK/busy_timeout pragmas, sessions
│   ├── models.py                # 4 ORM tables + UTCDateTime TypeDecorator
│   ├── schemas.py               # Strict Pydantic v2 API & extraction schemas
│   ├── routes/
│   │   └── students.py          # Exactly 2 endpoints: POST /updates, GET /profile
│   └── services/
│       ├── extractor.py         # GeminiExtractor (httpx) + RuleBasedExtractor
│       └── profile_service.py   # Dedupe, semantic guards, retries, atomic persistence
├── tests/
│   ├── conftest.py              # Isolated temp SQLite DB fixtures (never touches edulens.db)
│   └── test_students.py         # 6 test functions (22 cases)
├── .env.example                 # Safe template with empty GEMINI_API_KEY=
├── .gitignore                   # Excludes .env, *.db*, venvs, caches, .github/modernize/
├── requirements.txt             # Minimal dependencies, zero unused packages
├── AI_WORKFLOW.md               # Honest AI workflow, bugs caught & 50k-user scaling plan
└── README.md
```

---

## Running Tests

Tests run completely offline with isolated temporary SQLite databases and mocked Gemini calls (`httpx.MockTransport`).

```bash
pytest -v
```
*(Windows without activated `.venv`: `py -3.12 -m pytest -v`)*

**Latest verified run: `22 passed in 0.94s`**

| Test Function | What It Verifies |
|---|---|
| `test_submit_note_and_retrieve_profile` | `404` on unknown student, auto-create, lowercase ID normalization, explicit UTC timestamps, `source_note` linkage |
| `test_duplicates_conflicts_and_history_preservation` | Duplicate-note idempotency, case-insensitive skills, original EduLens example, interest drop/reactivate, single-goal pivot, **bulk-goal-wipe guard**, no-op notes |
| `test_invalid_inputs_and_malformed_ai_output_do_not_corrupt_db` | Empty/whitespace/overlong notes, malformed JSON, extra fields, bad student ID, malformed AI JSON, disallowed op, **semantic prompt injections**, HTTP `503`, timeout |
| `test_mocked_gemini_success_and_prompt_hardening` | Happy-path Gemini extraction, `x-goog-api-key` header (not URL), `maxOutputTokens: 1024`, case-insensitive `</STUDENT_NOTE>` escaping |
| `test_rule_based_extractor_regressions` | `"go"` verb false positive, `"not Rust"` negation, compound `"dropped A and B"`, goal prefix cleanup, `"now want ... which also pays well"`, original example |
| `test_concurrent_new_student_updates_succeed_without_lost_data` | **8 simultaneous distinct notes** (8/8 OK, 0 lost) + **8 simultaneous duplicates** (1 row, 7 idempotent) on SQLite |

---

## Security & Engineering Decisions

- **No silent Gemini fallback:** Failures return `502`/`503`/`504` rather than quietly running weaker regex rules.
- **Prompt-injection defense-in-depth:** API key sent in `x-goog-api-key` header, `</student_note>` tags escaped case-insensitively, `maxOutputTokens: 1024`, strict `extra="forbid"` Pydantic schema, explicit-intent + lexical-grounding guards on destructive ops (`remove_interest`, `replace_goal`), and a multi-goal bulk-wipe guard. *(Reduces blast radius; no prompt/lexical filter guarantees 100% LLM prompt-injection immunity.)*
- **Narrow error handling:** Retries expected SQLite lock/unique-constraint races with bounded backoff while letting unexpected constraint errors fail loudly as `500`.
- **Intentional non-goals:** No frontend, login/JWT, extra CRUD endpoints, Docker bloat, or unused dependencies.

## Known Limitations & Next Steps

- **Rule-based extractor** is intentionally lightweight—misses implied skills, nuanced paraphrasing, and complex nested negation. Use Gemini mode for richer notes.
- **Exact-string deduplication** merges `"TypeScript"` / `"typescript"` cleanly, not paraphrases like `"Discord bot"` vs `"bot for Discord"`.
- **Scaling to 50,000 students** (detailed in [AI_WORKFLOW.md](AI_WORKFLOW.md)): move Gemini calls behind a background queue (`202 Accepted`), migrate SQLite → PostgreSQL with `SELECT ... FOR UPDATE` per student, and maintain a golden evaluation set before prompt/model updates.

---

## Tech Stack

`Python 3.11+` · `FastAPI` · `Uvicorn` · `SQLAlchemy 2.0` · `Pydantic v2` · `SQLite (WAL)` · `httpx` · `python-dotenv` · `pytest`
