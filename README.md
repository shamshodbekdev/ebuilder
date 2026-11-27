# eBuilder

**eBuilder** is a multi-tenant Telegram bot constructor. Users pick a template, paste a bot token,
and get a running bot. There is no code to copy and no hosting to manage. Every tenant bot runs on
one shared, versioned runtime. Billing is ledger-based, and deposits arrive automatically through
Checkout.uz (Click / Payme / Plum) or HUMO card notifications.

> Stack: Python 3.11 · Aiogram 3 · FastAPI · PostgreSQL 16 · Redis 7 · SQLAlchemy 2 (async) ·
> Dishka (DI) · arq (background jobs) · structlog · Docker · Nginx

---

## Why another builder?

The competitive analysis ([`ANALYSIS.md`](ANALYSIS.md)) reviewed ~20 MB of existing PHP builders.
They all share the same design: copy a PHP template per bot, `str_replace` the token into it, and
store state in text files. eBuilder is designed against each of the flaws that design causes:

| Competitors | eBuilder |
|---|---|
| One PHP file copied per bot, token baked into source | One shared runtime; bots are DB rows; templates are Python plugins |
| Webhook URL contains the token, no secret check | Opaque `/webhook/{webhook_id}` + `X-Telegram-Bot-Api-Secret-Token` verified in constant time |
| Raw string SQL, `varchar` money | SQLAlchemy expressions, `BIGINT` tiyin, `CHECK` constraints |
| Read-modify-write balances, client-sent prices | Append-only ledger, atomic conditional updates, server-side prices |
| Scraped payment APIs, manual receipts | Signed Checkout.uz webhooks with idempotency + HUMO auto-matching |
| Billing "if minute == 00:00" inside handlers | Scheduled jobs in a dedicated worker |
| Broadcasts in the request thread | Rate-limited, resumable broadcast jobs |

---

## Architecture

### System context

```mermaid
flowchart LR
    subgraph Telegram
        TGP[Platform bot<br/>@eBuilder]
        TGT[Tenant bots<br/>@user_bot_1 … N]
        HUMOBOT[HUMO notification bot]
    end

    User((User)) --> TGP
    EndUser((Tenant's<br/>end-users)) --> TGT

    TGP -- webhook --> NGINX
    TGT -- webhook --> NGINX
    CHK[Checkout.uz API v2<br/>Click · Payme · Plum] -- payment webhook --> NGINX

    subgraph Host["ebuilder.uz (Docker)"]
        NGINX[Nginx<br/>TLS · rate limit] --> API
        API[api<br/>FastAPI + Aiogram dispatchers]
        WORKER[worker<br/>arq jobs + cron]
        HUMO[humo-listener<br/>Telethon · humo_auto_pay]
        PG[(PostgreSQL)]
        RD[(Redis<br/>FSM · cache · queue)]
        API --> PG & RD
        WORKER --> PG & RD
        HUMO --> PG & RD
    end

    HUMOBOT -. card notifications .-> HUMO
    API -- create invoice --> CHK
    API & WORKER -- Bot API --> Telegram
```

### Clean Architecture layers

```mermaid
flowchart TB
    subgraph P[presentation]
        direction LR
        P1[FastAPI routes<br/>telegram_webhook · payments · health]
        P2[Aiogram routers<br/>platform bot]
        P3[Tenant templates<br/>plugins]
    end
    subgraph A[application]
        direction LR
        A1[Use cases<br/>CreateBot · CreateDeposit · CreditDeposit · …]
        A2[Ports<br/>Repositories · UnitOfWork · PaymentGateway · TelegramGateway · TokenCipher]
    end
    subgraph D[domain]
        D1[Entities · Value objects · Domain errors<br/>User · Bot · Deposit · Transaction · Money]
    end
    subgraph I[infrastructure]
        direction LR
        I1[SQLAlchemy repos + UoW]
        I2[Redis]
        I3[Checkout.uz client]
        I4[HUMO listener adapter]
        I5[AES-GCM cipher]
    end

    P --> A
    A --> D
    I -. implements .-> A2
    I --> D
    DI[[di.py · Dishka container]] -. wires .-> P & I
```

The arrows show the only allowed import directions, and `tests/unit/test_architecture.py`
enforces them on every run.

### Bot creation flow

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant PB as Platform bot (handler)
    participant UC as CreateBot use case
    participant TG as TelegramGateway
    participant DB as PostgreSQL (UoW)

    U->>PB: choose template + plan
    PB->>U: "Send your bot token"
    U->>PB: 123456:ABC…
    PB->>UC: CreateBotCommand(owner, template_id, plan_id, token)
    UC->>TG: getMe(token)
    TG-->>UC: bot id, username (validates the token)
    UC->>DB: BEGIN; debit balance atomically (price from DB)
    UC->>DB: insert Bot(encrypted token, webhook_id, secret)
    UC->>TG: setWebhook(https://ebuilder.uz/webhook/{webhook_id}, secret_token)
    alt webhook set
        UC->>DB: COMMIT
        UC-->>PB: BotCreated
        PB-->>U: ✅ @user_bot is live
    else Telegram error
        UC->>DB: ROLLBACK (no charge)
        UC-->>PB: error code
    end
```

### Deposit flows

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant API as eBuilder API
    participant CHK as Checkout.uz
    participant H as humo-listener
    participant L as Ledger (PostgreSQL)

    rect rgb(235, 245, 255)
    note over U,L: Checkout.uz (Click / Payme / Plum)
    U->>API: Top up 50 000 UZS
    API->>L: Deposit(pending, provider=checkout)
    API->>CHK: create invoice
    CHK-->>U: payment page
    CHK->>API: POST /payments/checkout/webhook (signed)
    API->>API: verify signature · match deposit · check amount
    API->>L: credit once (UNIQUE provider_txn_id) → Transaction + balance
    API-->>U: ✅ balance credited
    end

    rect rgb(240, 255, 240)
    note over U,L: HUMO Auto Pay
    U->>API: Top up via HUMO
    API->>L: Deposit(pending, unique amount e.g. 50 017 UZS, TTL 15 min)
    API-->>U: "Transfer exactly 50 017 UZS to card ****"
    H->>H: Telethon receives HUMO notification
    H->>L: find pending deposit by unique amount → credit once
    end
```

### Data model

```mermaid
erDiagram
    USERS ||--o| BALANCES : has
    USERS ||--o{ BOTS : owns
    USERS ||--o{ DEPOSITS : makes
    USERS ||--o{ TRANSACTIONS : "ledger"
    DEPOSITS ||--o| TRANSACTIONS : "credits"
    BOTS ||--o{ TRANSACTIONS : "charged for"

    USERS { bigint id PK
            bigint telegram_id UK
            text   language
            bool   is_banned }
    BALANCES { bigint user_id PK
               bigint amount "tiyin, CHECK >= 0" }
    BOTS { uuid id PK
           bigint owner_id FK
           bigint telegram_bot_id UK
           text username
           text template_code
           bytea token_encrypted
           text webhook_id UK
           text status
           timestamptz paid_until }
    DEPOSITS { uuid id PK
               bigint user_id FK
               text provider
               bigint amount
               text status
               text external_id "UNIQUE per provider" }
    TRANSACTIONS { bigint id PK
                   bigint user_id FK
                   bigint amount "signed tiyin, append-only"
                   bigint balance_after
                   text kind
                   text idempotency_key UK
                   uuid deposit_id FK "UNIQUE when set" }
```

---

## Repository layout

```
.
├── src/ebuilder/          # application package (see CLAUDE.md §1)
├── tests/unit/            # fast tests, no I/O (domain rules, config, HTTP app)
├── tests/integration/     # real PostgreSQL: repositories, ledger concurrency, migrations
├── deploy/nginx/          # edge proxy image: TLS, rate limits, Telegram allow-list
├── deploy/scripts/        # operational scripts (certificate issuance)
├── Dockerfile             # multi-stage image shared by all Python services
├── docker-compose.yml     # production stack
├── .github/workflows/     # CI: lint, type-check, tests
├── ANALYSIS.md            # competitor analysis that drives the design
└── CLAUDE.md              # binding engineering guidelines
```

## Getting started (local)

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # fill in secrets
make check                    # ruff + mypy + unit tests
make test-integration         # repositories + ledger against a throwaway PostgreSQL (Docker)
make run                      # uvicorn on :8000
```

## Deployment (Docker)

```bash
cp .env.example .env              # set DB__PASSWORD, REDIS_PASSWORD, tokens, keys
docker compose up -d --build      # postgres, redis, api, nginx, certbot
deploy/scripts/issue-cert.sh admin@example.com   # first Let's Encrypt certificate
```

| Service | Role | Exposure |
|---|---|---|
| `nginx` | TLS termination, HTTP→HTTPS redirect, rate limiting, Telegram IP allow-list on `/webhook/` | `:80`, `:443` |
| `migrate` | One-shot `alembic upgrade head`; `api` starts only after it succeeds | internal only |
| `api` | FastAPI + Aiogram webhooks (non-root, read-only FS, all capabilities dropped) | internal only |
| `postgres` | PostgreSQL 16 (SCRAM auth) | internal network, no egress |
| `redis` | FSM, cache and job queue (password, AOF, `noeviction`) | internal network, no egress |
| `certbot` | Renews certificates every 12h; nginx reloads them automatically | outbound only |

On first boot nginx serves a temporary self-signed certificate, so it can answer ACME
challenges before a real one exists. `issue-cert.sh` refuses to run unless the domain's
A record resolves to this host. Only explicitly routed paths are proxied (`/webhook/`,
`/health/live`); everything else returns `404`, and TLS handshakes for unknown hostnames are
rejected.

## Configuration

All settings are environment variables, documented in [`.env.example`](.env.example) and parsed by
`src/ebuilder/config.py`. Nested settings use `__` as the delimiter (e.g. `DB__HOST`).

## Status

| Module | State |
|---|---|
| Project skeleton, config, logging, DI, health endpoint | ✅ |
| Docker / Nginx deployment | ✅ |
| Domain + database models, ledger | ✅ |
| Checkout.uz integration | ⏳ |
| HUMO Auto Pay listener | ⏳ |
| Bot construction flow + templates | ⏳ |

## Contributing

Read [`CLAUDE.md`](CLAUDE.md) first. Every change must pass `make check` and follow the
Conventional Commits protocol in §8.
