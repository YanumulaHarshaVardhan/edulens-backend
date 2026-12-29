# EduLens Student Living Profile API

A small, focused backend REST API built for the **EduLens Founding Internship Program – Backend Engineer Intern** assessment.

It converts unstructured natural-language student notes into structured, history-preserving student profiles covering **skills**, **interests**, **experiences**, and **career goals**—with **exactly two business endpoints**, zero required paid API keys, strict input/AI validation, semantic prompt-injection guardrails, and atomic relational storage.

---

## Architecture & Data Flow

```mermaid
flowchart LR
    C["Client / Swagger UI"] --> R["FastAPI Routes\n(app/routes/students.py)"]
    R --> V["Pydantic v2 Validation\n(app/schemas.py)"]
    V --> S["Profile Service\n(app/services/profile_service.py)"]
    S -->|"1. Short read:\ncheck note SHA-256"| DB[("SQLite\n(WAL + FK enabled)")]
    S -->|"2. Extract outside\nDB write lock"| E{"Extractor\n(app/services/extractor.py)"}
    E -->|"GEMINI_API_KEY set"| G["Gemini REST API\n(httpx + JSON mode)"]
    E -->|"Offline / rules mode"| RB["Rule-Based Extractor\n(deterministic regex)"]
    G --> EV["Strict Schema +\nSemantic Guards"]
    RB --> EV
    EV -->|"3. Atomic transaction\n(bounded retry on race)"| DB
```

**Request flow for `POST /students/{id}/updates`:**
1. Validate student ID (`^[a-zA-Z0-9_-]{1,64}$`, normalized lowercase) and note (non-empty, ≤ 2,000 chars stripped).
2. Run a short read to check if `(student_id, sha256(normalized_note))` already exists. Release the snapshot (`db.rollback()`) before external network I/O so no SQLite lock is held during Gemini calls.
3. Run **Gemini** (via `httpx` REST call with `x-goog-api-key` header, `maxOutputTokens: 1024`, case-insensitive `<student_note>` tag escaping, and strict timeout) or the **offline rule-based extractor**.
4. Validate extracted JSON strictly against `ExtractionResult` (`extra="forbid"`, narrow operation enum) **and** run semantic safety guards requiring explicit intent + lexical grounding for destructive ops (`remove_interest`, `replace_goal`). On failure, return `502`/`503`/`504` and **do not modify the database**.
5. Persist the student (auto-created if new), note, item updates, and append-only audit log inside **one atomic database transaction** with bounded retry for expected SQLite lock/unique-race conflicts.

---

## Technology Stack

- **Python 3.11+**
- **FastAPI** + **Uvicorn** (auto-generated Swagger UI at `/docs`)
- **SQLite** (WAL mode, `foreign_keys = ON`, `busy_timeout = 5000`)
- **SQLAlchemy 2.0 ORM** (with explicit UTC `TypeDecorator` timestamps)
- **Pydantic v2**
- **httpx** (Gemini REST API client + `MockTransport` in tests)
- **python-dotenv**
- **Pytest**

---

## Database Design

Four normalized relational tables separate current profile state from immutable history:

| Table | Purpose | Key Constraints & Indexes |
|---|---|---|
| `students` | Canonical student record for referential integrity and reliable 404 checks. | `PK (id)` |
| `student_notes` | Immutable log of submitted raw notes and which extractor ran. | `FK (student_id)`, `UNIQUE (student_id, content_hash)`, `INDEX (student_id, created_at)` |
| `profile_items` | Current structured state (`skill`, `interest`, `experience`, `goal`). | `FK (student_id)`, `UNIQUE (student_id, category, normalized_value)`, `CHECK category`, `INDEX (student_id, category, is_active)` |
| `profile_changes` | Append-only audit trail (`added`, `removed`, `reactivated`) linking each change to its source note. | `FK (student_id)`, `FK (note_id)`, `FK (profile_item_id)`, `CHECK action`, `INDEX (student_id, created_at)` |

All timestamps are stored and returned as **timezone-aware UTC ISO-8601 strings** (e.g., `2026-12-29T04:15:00.123456+00:00`).

### Why all four tables are necessary
- **Without `students`**: No canonical parent row for FK integrity, timestamps, or distinguishing `200 OK` vs `404 Not Found` for a student whose only note had zero extractable updates.
- **Without `student_notes`**: You would duplicate `raw_text` onto every `profile_changes` row, lose `(student_id, content_hash)` duplicate-note protection, and lose no-op notes.
- **Without `profile_items` (pure event sourcing)**: Every `GET /profile` would replay all historical events, and the DB couldn't enforce `UNIQUE (student_id, category, normalized_value)`.
- **Without `profile_changes`**: State updates would overwrite history and lose which note caused each change.

---

## Setup & Installation

### 1. Create and activate a virtual environment

**Windows (PowerShell):**
```powershell
# Use py -3.12 if "python" opens the Microsoft Store stub on your machine
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure environment variables

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./edulens.db` | SQLAlchemy database URL |
| `EXTRACTOR_MODE` | `auto` | `auto` (Gemini if key set, else rules), `gemini`, or `rules` |
| `GEMINI_API_KEY` | *(empty)* | Optional Google Gemini API key (keep ONLY in local `.env`) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Active Gemini model name (`gemini-2.0-flash` is EOL; `gemini-2.5-flash` is deprecated) |
| `GEMINI_TIMEOUT_SECONDS` | `10.0` | Strict HTTP timeout for Gemini calls |
| `MAX_NOTE_LENGTH` | `2000` | Max stripped note length (~300–350 words) |
| `MAX_RAW_NOTE_LENGTH` | `4000` | Max raw note length before stripping whitespace |

> **Security note:** Never put real API keys in `.env.example` or commit `.env`.

### 4. Run offline (no API key required)
Leave `GEMINI_API_KEY=` blank (default `EXTRACTOR_MODE=auto`). The API automatically uses the deterministic `RuleBasedExtractor` with zero external network calls or paid keys.

### 5. Enable Gemini extraction (optional)
Add your key to your local `.env`:
```env
EXTRACTOR_MODE=gemini
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```
The key is sent in the `x-goog-api-key` HTTP header (never in URL query strings) and is never echoed in API responses or errors.

### 6. Start the FastAPI server

Inside an activated `.venv`:
```bash
uvicorn app.main:app --reload
```
Or directly on Windows without activating `.venv`:
```powershell
py -3.12 -m uvicorn app.main:app --reload
```
- **API base URL:** `http://127.0.0.1:8000`
- **Swagger UI:** `http://127.0.0.1:8000/docs`

---

## API Usage & Examples

This service implements **exactly two business endpoints**:

### 1. `POST /students/{id}/updates`

**curl (macOS / Linux / Git Bash):**
```bash
curl -X POST "http://127.0.0.1:8000/students/stu_001/updates" \
  -H "Content-Type: application/json" \
  -d '{"note": "I learned Python and built a chatbot using FastAPI."}'
```

**PowerShell (Windows):**
```powershell
Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8000/students/stu_001/updates" `
  -ContentType "application/json" `
  -Body '{"note": "I learned Python and built a chatbot using FastAPI."}' | ConvertTo-Json -Depth 5
```

**Example response (`200 OK`):**
```json
{
  "student_id": "stu_001",
  "student_created": true,
  "note_id": 1,
  "duplicate_note": false,
  "extractor_used": "rules",
  "changes_applied": [
    {
      "category": "skill",
      "action": "added",
      "previous_value": null,
      "new_value": "Python"
    },
    {
      "category": "skill",
      "action": "added",
      "previous_value": null,
      "new_value": "FastAPI"
    },
    {
      "category": "experience",
      "action": "added",
      "previous_value": null,
      "new_value": "Built a chatbot using FastAPI"
    }
  ],
  "skipped_operations": [],
  "message": "Applied 3 profile change(s)."
}
```

### 2. `GET /students/{id}/profile`

Optional query parameter: `?history_limit=20` (range `1–100`).

```bash
curl "http://127.0.0.1:8000/students/stu_001/profile"
```

**Example response (`200 OK`):**
```json
{
  "student_id": "stu_001",
  "skills": [
    {
      "value": "Python",
      "created_at": "2026-12-29T04:15:00.123456+00:00",
      "updated_at": "2026-12-29T04:15:00.123456+00:00"
    },
    {
      "value": "FastAPI",
      "created_at": "2026-12-29T04:15:00.124100+00:00",
      "updated_at": "2026-12-29T04:15:00.124100+00:00"
    }
  ],
  "interests": [],
  "experiences": [
    {
      "value": "Built a chatbot using FastAPI",
      "created_at": "2026-12-29T04:15:00.124100+00:00",
      "updated_at": "2026-12-29T04:15:00.124100+00:00"
    }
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

### Error status codes
- `400 Bad Request` — malformed JSON body
- `404 Not Found` — student does not exist on `GET /profile`
- `409 Conflict` — concurrent SQLite write conflict after bounded retries
- `422 Unprocessable Entity` — empty/whitespace note, note too long, extra fields, or invalid student ID
- `502 Bad Gateway` — Gemini returned malformed JSON, schema-invalid ops, or suspicious destructive ops blocked by semantic guards
- `503 Service Unavailable` — Gemini unreachable or returned an HTTP error
- `504 Gateway Timeout` — Gemini request timed out
- `500 Internal Server Error` — unexpected database error (rolled back atomically; never disguised as `409`)

---

## Running Automated Tests

Tests use isolated temporary SQLite databases (never touching `edulens.db`) and mock Gemini via `httpx.MockTransport`—no internet access or API key needed.

```bash
pytest -v
```
*(Or `py -3.12 -m pytest -v` on Windows without activating `.venv`.)*

The suite covers:
1. `test_submit_note_and_retrieve_profile` — 404 handling, auto-create, lowercase ID normalization, explicit UTC timestamps, and `source_note` linkage.
2. `test_duplicates_conflicts_and_history_preservation` — SHA-256 duplicate idempotency, case-insensitive skill dedupe, original assessment example, interest drop/reactivate, single-goal pivot, **multi-goal bulk-wipe guard**, and no-op note recording.
3. `test_invalid_inputs_and_malformed_ai_output_do_not_corrupt_db` — parameterized checks for invalid requests, malformed AI JSON, disallowed ops, **semantic prompt-injection attacks**, Gemini `503`, and Gemini timeout.
4. `test_mocked_gemini_success_and_prompt_hardening` — happy-path mocked Gemini response, `x-goog-api-key` header safety, `maxOutputTokens`, and case-insensitive `</STUDENT_NOTE>` escaping.
5. `test_rule_based_extractor_regressions` — parameterized checks for `"go"` verb false positive, `"not Rust"` negation, compound `"dropped A and B"`, goal leading-word stripping, `"now want ... which also pays well"`, and the original example.
6. `test_concurrent_new_student_updates_succeed_without_lost_data` — 8 simultaneous distinct notes and 8 simultaneous duplicate notes against a brand-new student on SQLite.

---

## Engineering Decisions & Known Limitations

- **Defense-in-depth, not 100% prompt-injection immunity:** Wrapping student notes, escaping XML tag variants case-insensitively, capping `maxOutputTokens`, enforcing strict Pydantic schemas (`extra="forbid"`), and running semantic intent/lexical-grounding guards on destructive operations dramatically reduce blast radius. **However, no prompt or lexical filter can guarantee complete prompt-injection immunity for LLM outputs.**
- **No silent fallback from Gemini to rules:** Returning `502`/`503`/`504` prevents quietly applying weaker regex guesses when the caller expects Gemini.
- **Bulk goal deactivation guard:** An unspecified `replace_goal` (`previous_value: null`) replaces an existing goal only when 1 active goal exists; if 2+ goals are active, it preserves existing goals and adds the new one rather than wiping everything.
- **`RuleBasedExtractor` limits:** Lightweight deterministic helper covering common phrasing, simple skill negation (`not Rust`), Go context matching, and compound drops (`dropped A and B`). It will still miss subtle paraphrasing, implied skills, or complex nested negations.
- **Exact-string deduplication only:** `"TypeScript"` and `"typescript"` merge cleanly; semantically identical phrasing (e.g., `"Discord bot"` vs `"bot for Discord"`) requires embeddings or LLM-assisted matching at larger scale.
- **Single-node SQLite concurrency:** WAL mode, `busy_timeout=5000`, and bounded retries handle light concurrency cleanly (8/8 verified), but sustained multi-writer production load should migrate to PostgreSQL with row-level locking (`SELECT ... FOR UPDATE`).
#   e d u l e n s - b a c k e n d  
 