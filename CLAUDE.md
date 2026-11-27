# CLAUDE.md — Engineering Guidelines for eBuilder

These rules are **binding** for every contributor (human or tool). If a change cannot satisfy a rule,
the rule wins and the change is redesigned. Rationale for most rules is in `ANALYSIS.md` §3 — each
one exists because a competitor shipped the corresponding bug.

---

## 1. Architecture (Clean Architecture, strictly layered)

```
src/ebuilder/
├── domain/          # Pure business model. Zero I/O, zero frameworks.
├── application/     # Use cases + ports (Protocols) the use cases depend on.
├── infrastructure/  # Adapters: SQLAlchemy, Redis, Telegram API, Checkout.uz, HUMO, crypto.
├── presentation/    # Delivery: FastAPI routes, Aiogram routers/handlers, tenant templates.
├── entrypoints/     # Process bootstraps (api, worker, humo-listener). Wiring only.
├── config.py        # pydantic-settings; the only place that reads env vars.
└── di.py            # Dishka providers; the only place that knows concrete classes.
```

### Dependency rule (enforced by `tests/unit/test_architecture.py`)
| Layer | May import | Must NOT import |
|---|---|---|
| `domain` | stdlib, `domain` | anything else (no pydantic, no sqlalchemy, no aiogram) |
| `application` | `domain`, `application` | `infrastructure`, `presentation`, frameworks |
| `infrastructure` | `domain`, `application`, libraries | `presentation` |
| `presentation` | `application`, `domain` (types only), aiogram/fastapi | `infrastructure` concrete classes (get them via DI) |

- **Ports** live in `application/ports/` as `typing.Protocol`. Infrastructure implements them.
- **Use cases** are classes with a single public `async def __call__(self, cmd) -> Result`, taking a
  frozen dataclass command. One use case = one file = one business operation.
- Handlers (HTTP or Telegram) are **thin**: parse → call use case → render. No business logic,
  no SQL, no `if balance >= price` in a handler.
- Dependency Injection via **Dishka** (`di.py`). No module-level singletons, no service locators,
  no `global`.

## 2. Money, billing and ledgers
- Money is **`int` in tiyin** (1 UZS = 100 tiyin) wrapped in the `Money` value object. Never `float`,
  never `Decimal` in domain, never strings. DB columns are `BIGINT`.
- Every balance change is a **ledger entry** (`transactions` table, append-only). `balances` is a
  cached projection updated **in the same DB transaction** with an atomic conditional update:
  `UPDATE balances SET amount = amount - :x WHERE user_id = :u AND amount >= :x`.
  Read-modify-write in Python is forbidden.
- Every externally-triggered credit carries an **idempotency key** (provider + external id) backed by
  a `UNIQUE` constraint. Duplicate webhooks must be a no-op that returns success.
- Prices are **always** resolved server-side from the DB. Callback data / client payloads carry IDs
  only, never amounts.

## 3. Security (non-negotiable)
- **SQL**: SQLAlchemy Core/ORM expressions only. String-formatted SQL (`f"…{x}…"`, `%`, `.format`)
  near `text()` is a review blocker.
- **Tenant bot tokens** are encrypted at rest (AES-GCM via `TokenCipher` port). Plaintext tokens never
  appear in logs, URLs, exceptions, or DB. Log a token only as `token_fingerprint` (keyed
  HMAC-SHA256, 16 hex; see `infrastructure/security/token_cipher.py`).
- **Webhooks** (Telegram): path is `/webhook/{webhook_id}` where `webhook_id` is a random opaque id
  (never the token). Every request must carry `X-Telegram-Bot-Api-Secret-Token`, compared with
  `hmac.compare_digest`. Mismatch → `401` and a warning log.
- **Payment webhooks**: verify signature/secret **before** parsing business fields; reject on
  mismatch; constant-time comparison; amounts are cross-checked against our own `Deposit` record.
- **User text** rendered with `parse_mode=HTML` must go through `aiogram.utils.formatting` or
  `html.escape`. No raw f-string interpolation of user-controlled strings into HTML.
- Rate limiting at two levels: Nginx (`limit_req`) and an Aiogram throttling middleware (Redis).
- Secrets come only from env / Docker secrets. `.env` is never committed; `.env.example` lists keys
  with dummy values.
- `references/` contains third-party code with live credentials: **never commit, never import,
  never execute.**

## 4. Reliability
- No long work inside a webhook request. Anything that can exceed ~1s (broadcasts, mass webhook
  re-registration, subscription expiry) is enqueued to the **arq worker**.
- Scheduled jobs run in the worker (`cron_jobs`), never "if current minute == 00:00" in a handler.
- Outgoing Telegram calls in bulk respect `retry_after` (429) and global ≤ 25 msg/s per bot.
- FSM state lives in Redis with TTL. No state in local files.
- Every external call has an explicit timeout. `httpx.AsyncClient` instances are shared via DI.

## 5. Code style
- Python **3.11**, `from __future__ import annotations` in every module.
- `ruff` (lint + format) and `mypy --strict` must pass with **zero** errors. No blanket `# type: ignore`;
  if unavoidable, use `# type: ignore[code]  # reason`.
- Naming: modules `snake_case`, classes `PascalCase`, use cases are verbs (`CreateBot`, `CreditDeposit`),
  ports are nouns (`BotRepository`, `PaymentGateway`).
- Domain entities are `@dataclass(slots=True)`; value objects are `@dataclass(frozen=True, slots=True)`.
- Errors: domain errors subclass `DomainError` with a stable `code: str`. Presentation maps codes to
  user-facing (i18n) messages. Never `except Exception: pass`. Catch narrowly; re-raise with context.
- No `print`. Logging via `structlog.get_logger(__name__)` with **event-style** messages and
  key/value context: `log.info("deposit.credited", deposit_id=..., amount=...)`.
- Public functions/classes have docstrings explaining *why*, not *what*.
- Max function length ~50 lines; max file ~400 lines. Split before it grows.

## 6. Tests
- `pytest` + `pytest-asyncio`. Domain and application layers are tested with **in-memory fakes**
  of ports (`tests/fakes/`), no mocks of our own classes.
- Every use case: happy path + each domain error path. Every payment adapter: signature valid,
  invalid, duplicate (idempotent), amount mismatch.
- Integration tests (`-m integration`) run against real Postgres/Redis from docker compose.
- Bugs get a regression test before the fix.
- Coverage target: domain + application ≥ 90%.

## 7. Database & migrations
- Alembic only; autogenerate, then review by hand. Migrations are forward-only in production.
- Every table: `id` (BIGINT identity or UUID), `created_at`, `updated_at` (timezone-aware UTC).
- All timestamps are `datetime` with `tzinfo=UTC`. Naive datetimes are a bug (`ruff DTZ` enforces).
- Foreign keys, `NOT NULL` and `CHECK (amount >= 0)` constraints are part of the design, not optional.

## 8. Git protocol
- Branch: `main` is always deployable.
- **Conventional Commits** with scope: `feat(payments): …`, `fix(webhook): …`, `docs(readme): …`,
  `test(billing): …`, `refactor(…)`, `build(docker): …`, `ci: …`, `chore: …`.
- Subject ≤ 72 chars, imperative mood. **Body is mandatory** for non-trivial commits: *what* changed
  and *why*, wrapped at 72 columns.
- Commits are **atomic and complete**: lint, type-check and tests pass at every commit. No WIP commits.
  Related work is grouped (e.g. a whole payment provider in one or two commits).
- Author identity is fixed in repo config: **Shamshodbek &lt;shamshodbekdev@gmail.com&gt;**.
  No `Co-Authored-By` trailers. No mention of AI tools in commit messages, code, or docs.
- Never commit secrets, `.env`, Telethon `*.session` files, or `references/`.

## 9. Definition of Done
1. `make check` passes (ruff, mypy, pytest).
2. New behaviour is covered by tests; new config keys added to `.env.example` and `config.py`.
3. README / docs updated if behaviour or operations changed.
4. Logs for the new path are structured and contain no secrets.
