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
    API->>L: Deposit(pending, provider=checkout) — committed first
    API->>CHK: create_payment (Idempotency-Key = deposit id,<br/>webhook_url = /payments/checkout/webhook/{deposit}/{HMAC})
    CHK-->>U: payment page
    CHK->>API: webhook (unsigned, body ignored)
    API->>API: verify HMAC token in URL (constant time)
    API->>CHK: status_payment(uuid) — authenticated, authoritative
    API->>L: lock deposit · check amount · credit once (ledger key = deposit id)
    note over API,CHK: worker polls pending deposits every minute,<br/>so lost webhooks never lose money
    end

    rect rgb(240, 255, 240)
    note over U,L: HUMO Auto Pay
    U->>API: Top up via HUMO
    API->>L: Deposit(pending, unique amount e.g. 50 017 UZS)<br/>partial UNIQUE index on pending HUMO amounts
    API-->>U: "Transfer exactly 50 017 UZS to card ****"
    H->>H: humo_auto_pay (Telethon) parses @HUMOcardbot notification
    H->>L: lock pending deposit with that amount → credit once<br/>(external id = Telegram message id, UNIQUE)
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
| `worker` | arq jobs: notification delivery (every 5 s), subscription expiry and Checkout.uz reconciliation (every minute), deposit expiry (every 5 min), admin summary (09:00 Tashkent) | outbound only |
| `humo` | HUMO auto-pay listener; one replica; opt-in via `--profile humo` | outbound only |
| `api` | FastAPI + Aiogram webhooks (non-root, read-only FS, all capabilities dropped) | internal only |
| `postgres` | PostgreSQL 16 (SCRAM auth) | internal network, no egress |
| `redis` | FSM, cache and job queue (password, AOF, `noeviction`) | internal network, no egress |
| `certbot` | Renews certificates every 12h; nginx reloads them automatically | outbound only |

On first boot nginx serves a temporary self-signed certificate, so it can answer ACME
challenges before a real one exists. `issue-cert.sh` refuses to run unless the domain's
A record resolves to this host. Only explicitly routed paths are proxied (`/webhook/`,
`/health/live`); everything else returns `404`, and TLS handshakes for unknown hostnames are
rejected.

## Payments

Both providers are optional. Each one is enabled by the presence of its `CHECKOUT__*` /
`HUMO__*` settings (see `.env.example`).

**Checkout.uz (API v2).** Checkout.uz does not sign webhooks or document their payload, so
eBuilder never trusts a webhook's content:

1. every invoice gets its own webhook URL with an HMAC-SHA256 token of the deposit id,
   checked in constant time;
2. a valid call only *triggers* a status lookup over the authenticated API;
3. the deposit row is locked, the provider amount must equal the deposit amount, and the
   ledger credit is keyed by the deposit id, so duplicate or concurrent deliveries credit once;
4. the worker reconciles pending deposits every minute, so a lost webhook never loses money.

**HUMO auto-pay.** The `humo` service runs
[`humo_auto_pay`](https://github.com/shamshodbekdev/humo_auto_pay) (pinned to v0.1.0) on a
Telegram user session. Each deposit gets a unique amount (requested + 1–999 UZS). A
partial unique index guarantees that no two pending HUMO deposits share an amount. An incoming
transfer settles the deposit whose amount matches exactly. Transfers that match no deposit are
never guessed: they are logged as `humo.unmatched_payment` for an operator.

**"Balance credited" message.** Settling a deposit (either provider) writes a notification row
in the same transaction as the ledger credit (a transactional outbox). The worker delivers it
through the platform bot within seconds, in the user's language, with their current balance.
A rolled-back credit never produces a message, and a message is not lost if a process dies
right after the commit. Delivery is retried with backoff for about two hours. It stops early
if the user blocked the bot, and respects Telegram's `retry_after`. Rows are claimed with
`FOR UPDATE SKIP LOCKED`, so parallel workers never send the same message twice.

```bash
# one-time: create the Telethon session (interactive; prints HUMO__SESSION_STRING)
docker compose run --rm humo ebuilder-humo login
docker compose --profile humo up -d humo
```

## Subscriptions

A bot is served only while it is active and `paid_until` is in the future. The tenant runtime
checks this on every update, so a bot stops answering the moment its period ends. Every
minute the worker then suspends such bots. The status change and the owner's "bot suspended"
message (via the outbox) commit together, and the bot's webhook is removed so Telegram stops
sending updates. The bot's settings and data are kept. Rows are claimed with
`FOR UPDATE SKIP LOCKED`, so overlapping runs never suspend or notify twice.

Owners renew from **📋 My bots → 🔄 Renew**, choosing a plan paid from their balance. Time
left on the subscription is kept, and a suspended bot restarts from the moment of renewal.
The price comes from the catalog, the bot row is locked so concurrent renewals each add
their full period, and the ledger debit is keyed by the button tapped, so a double tap
charges once. Renewing a suspended bot re-registers its webhook before charging, so a
Telegram failure costs nothing, and the bot is back online as soon as the payment commits.

Every day at 09:00 (Tashkent) the admin set in `TELEGRAM__ADMIN_ID` gets a summary: active
bots, bots expiring within 3 days, bots suspended in the last 24 hours, and deposits received.
The admin must have started the platform bot once, because Telegram does not let bots message
users first.

## Configuration

All settings are environment variables, documented in [`.env.example`](.env.example) and parsed by
`src/ebuilder/config.py`. Nested settings use `__` as the delimiter (e.g. `DB__HOST`).

## Status

| Module | State |
|---|---|
| Project skeleton, config, logging, DI, health endpoint | ✅ |
| Docker / Nginx deployment | ✅ |
| Domain + database models, ledger | ✅ |
| Checkout.uz integration | ✅ |
| HUMO Auto Pay listener | ✅ |
| Deposit notifications (outbox) | ✅ |
| Subscription expiry, admin daily summary | ✅ |
| Subscription renewal | ✅ |
| Bot construction flow + templates | ⏳ |

## Contributing

Read [`CLAUDE.md`](CLAUDE.md) first. Every change must pass `make check` and follow the
Conventional Commits protocol in §8.
