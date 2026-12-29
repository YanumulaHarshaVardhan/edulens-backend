# AI_WORKFLOW.md

> This document honestly separates **what AI assisted with**, **issues caught by AI during review**, **decisions I approved**, and **`[TODO]` items that only I can complete** after running the project myself. Edit every `[TODO]` in your own words before submitting.

---

## 1. Why did I use AI?

### Parts AI helped with
- Planning the 4-table relational architecture, API contracts, and edge-case checklist before writing code.
- Generating the FastAPI + SQLAlchemy 2.0 + Pydantic v2 implementation, `GeminiExtractor` (`httpx`), `RuleBasedExtractor`, `pytest` suite, `README.md`, and `.env.example`.
- Performing a line-by-line code audit and running empirical concurrency/extractor probes to expose bugs in the initial generated code.
- Verifying active Gemini API model names (`gemini-3.5-flash-lite` vs deprecated/EOL `gemini-2.0-flash` and `gemini-2.5-flash`).

### Decisions I made / approved (and why)
- **Approved scope:** Keep the API strictly to 2 business endpoints with zero frontend, auth/JWT, or extra CRUD endpoints to stay aligned with the 3–4 hour assessment rubric.
- **Approved stack:** Python 3.12 + FastAPI + SQLAlchemy 2.0 + Pydantic v2 + SQLite (WAL mode) for clean validation and zero-setup offline execution.
- **Approved safety rules:** Idempotent `200 OK` (`duplicate_note: true`) for repeated notes, fail-fast (`502`/`503`/`504`) instead of silent fallback on Gemini errors, explicit UTC ISO-8601 timestamps, and keeping the exposed API key strictly out of `.env.example`.
- **[TODO: Add your own personal wording on why you chose Python/FastAPI over Node.js/TypeScript and any design trade-off you disagreed with or modified.]**

---

## 2. How did I use AI to think through the problem?

These are **actual prompts** used during our development session:

### Prompt 1 — Architecture & Trade-offs Before Writing Code
> *"Start with Phase 1 and Phase 2 only."* (with requirements to design `students`, `student_notes`, `profile_items`, and `profile_changes`, justify all four tables, and identify ambiguous cases before generating code.)

**Outcome:** Separated current profile state (`profile_items`) from immutable history (`profile_changes`) and raw notes (`student_notes`), kept Gemini HTTP calls outside SQLite write transactions, and split `add_goal` vs `replace_goal` so new goals do not blindly overwrite existing ones.

### Prompt 2 — Independent Code Audit (Not Blindly Trusting Generated Code)
> *"Act as a Senior Backend Engineer and technical interviewer at EduLens. Review my entire existing project located at: `e:\OneDrive\Documents\edulens`... Do not blindly assume the generated code is correct... Check whether prompt-injection protections are sufficient. Do not assume schema validation alone prevents prompt injection."*

**Outcome — real issues caught by the audit (AI-discovered, then approved by me to fix):**
1. **Exposed API key in `.env.example`:** A real-looking Gemini API key was accidentally placed in `.env.example` (which is not gitignored). Removed from `.env.example` (set to empty `GEMINI_API_KEY=`); I am manually revoking and regenerating the key.
2. **New-student concurrency bug (7/8 threads failed with `409`):** When 8 threads simultaneously sent *different* notes for a brand-new student, 1 won `INSERT INTO students` and 7 raised `ProfileConflictError` because `IntegrityError` was not retried for expected unique-constraint races. Fixed with bounded retries and narrowed `_is_recoverable_unique_conflict(...)` so unrelated DB constraint errors are never hidden as `409`.
3. **Rule-based extractor false positives & misses:**
   - `"I want to go to the library and rest."` falsely extracted `Go` as a programming skill because bare lowercase `"go"` was in `KNOWN_SKILLS`.
   - `"I learned Python, not Rust."` extracted both `Python` and `Rust` (no negation check).
   - `"I dropped biology club and debate club."` missed `debate club` because clause splitting broke on `and`.
   - `"I also want to explore data engineering."` kept awkward leading `"To "`.
   - `"I now want a backend role, which also pays well."` risked misclassification from a naive `"also" in clause` check.
4. **Why structural JSON validation alone cannot stop prompt injection:** Strict Pydantic checks (`extra="forbid"`, narrow enum) block `"op": "delete_all"`, **but** schema-valid JSON like `{"op": "remove_interest", "value": "Biology Club"}` or `{"op": "replace_goal", "value": "Quit tech", "previous_value": null}` still passes schema validation!
5. **Naive SQLite timestamps & test DB leak:** SQLite stripped `+00:00` on read (contradicting `README.md`), and `TestClient` lifespan created an empty `edulens.db` in the repo root.
6. **Outdated Gemini model name:** Initial code defaulted to `gemini-2.0-flash` (EOL). Web verification confirmed `gemini-3.5-flash-lite` is the current supported target.

### Prompt 3 — Targeted Fixes & Verification
> *"I approve the proposed fixes. Act as a Senior Backend Engineer and fix all confirmed issues identified during your previous audit of my existing EduLens project... Do not rebuild the project from scratch. Modify the existing implementation while preserving its simple architecture."*

**Outcome:** Implemented targeted fixes across `.env.example`, `.gitignore`, `config.py`, `models.py`, `schemas.py`, `main.py`, `extractor.py`, `profile_service.py`, `conftest.py`, `test_students.py`, and `README.md`, including:
- Case-insensitive `<student_note>` tag escaping + `maxOutputTokens: 1024`.
- Semantic intent & lexical-grounding guards on destructive operations (`remove_interest`, `replace_goal`) + bulk goal-wipe guard when 2+ goals are active.
- Explicit `UTCDateTime` SQLAlchemy `TypeDecorator` for ISO-8601 `+00:00` timestamps.
- Test isolation via `app.state.skip_init_db = True`.
- Removed unused `ChangeAction.UPDATED` enum/CHECK value and simplified duplicated `add_*` dispatch.

*(Note: Structural schema validation and lexical guards meaningfully reduce prompt-injection blast radius, but cannot guarantee 100% immunity for LLM outputs.)*

---

## 3. My Personal Verification & Observations (`[TODO]`)

> **Honesty rule:** Only keep claims here that you personally ran or decided.

- **Key rotation:** `[TODO: Confirm you revoked and regenerated the exposed Gemini API key in Google AI Studio.]`
- **Manual API testing I ran myself:** `[TODO: List the actual Swagger UI / PowerShell / pytest commands you ran and what you saw.]`
- **One thing I checked or questioned myself:** `[TODO: Write 2–3 sentences in your own voice about a part of the code you inspected and what you learned from it.]`
- **Decision I would explain in an interview:** `[TODO: Write 1–2 sentences on why you accepted the bulk-goal-wipe guard or rule-based extractor trade-off.]`

---

## 4. How would I scale this to 50,000 students?

If EduLens grew to 50,000 active students using real Gemini calls, these are the first bottlenecks that would hit *this exact codebase* and the practical next steps:

### 1. AI Latency, Rate Limits & API Cost
- **Current bottleneck:** `POST /students/{id}/updates` calls Gemini synchronously (`httpx`, 10s timeout). Burst traffic ties up workers, triggers `429` rate limits, and increases token spend.
- **Next step & trade-off:** Enqueue extraction onto a background worker (e.g., Redis + Celery/RQ or SQS), persist the raw note immediately as `pending`, and return `202 Accepted`. Keep SHA-256 deduplication so repeat notes never call Gemini. *Trade-off:* Eventual consistency (clients poll/subscribe instead of getting the final diff synchronously).

### 2. Concurrent Profile Updates & SQLite Single-Writer Limits
- **Current bottleneck:** SQLite allows only one writer at a time across the whole DB file. Even with WAL mode and bounded retries (8/8 verified in tests), high concurrent writes across thousands of students will hit lock contention.
- **Next step & trade-off:** Migrate to **PostgreSQL** (same SQLAlchemy models + Alembic migrations) and lock per student with `SELECT ... FOR UPDATE` on the `students` row so Student A never blocks Student B. Add an `Idempotency-Key` header alongside `(student_id, content_hash)`. *Trade-off:* More operational overhead (managed DB, connection pooling, migrations) than a local `.db` file.

### 3. Extraction Accuracy & Semantic Deduplication
- **Current bottleneck:** Exact normalized-string matching catches `"TypeScript"` vs `"typescript"`, not `"Discord bot"` vs `"bot for Discord"`. Zero-shot Gemini prompts also lack regression tracking.
- **Next step & trade-off:** Pass a compact capped list of the student's current active profile items as read-only context, maintain a golden evaluation set (50–100 tricky student notes with expected ops) before changing prompts/models, and monitor `502`/`503`/`504` rates and semantic-guard rejections. *Trade-off:* Slightly higher input-token cost and extra care needed to avoid leaking prompt instructions through old profile values.
