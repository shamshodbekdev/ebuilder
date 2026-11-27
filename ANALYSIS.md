# Competitor Analysis: Telegram Bot Builders

> Scope: every archive and script in `references/`. Extracted copies were reviewed statically; no code was run.
> Secrets found in the sources (bot tokens, DB passwords, payment keys) are **redacted** here on purpose.

## 1. What was analyzed

| Source | Type | Main entry point | Size |
|---|---|---|---|
| RiseBuilder.zip | Builder (MySQL + files) | `RiseBuilder.php`, `sql.php` | 3.8k LOC |
| (@BG_BuilderBot)kodi.zip | RiseBuilder fork, 107 templates | `RiseBuilder/index.php`, `payme.php` | 7.3k LOC |
| Micro_Builder(@TexnoPHPUz).zip | RiseBuilder fork + Payeer/Payme | `aindex (2).php`, `sql.php` | 6.6k LOC |
| VipBuilder.zip | Builder (files only) | `livebuilder2022.php` + `bepul/ pullik/ Maxsus/ Probot/` | 6.7k LOC |
| CreateMaker.zip | Builder + "builder-of-builders" | `CreateMaker.php`, `MakerBot.php`, `KonstruktorBot.php` | 12.5k LOC |
| robot.zip | Builder (files only) | `inetCreate.php` | 2.8k LOC |
| goldbuilder.php | Builder + PHP code market + games | single file | 11.5k LOC |
| LiteBuilderBot.php, Newedit.php, neyasc.php, grand_earn.php | Builders (forks of the CreateMaker family) | single files | 4–6k LOC each |
| bot (2) (2).php | Referral/earn bot | single file | 2.4k LOC |
| ShowSMS.zip | Virtual-number + SMM reseller bot with web panel | `bot/ShowSMS.php`, `system/`, `wep_site/` | 2k LOC + web |
| bots.zip | SMM panel website (UzbekGrams) + `smmapibot` + Zakazbot | `index.php`, `smmapibot/bot.php` | 2.9k LOC bot |
| RiseBuilder.zip (standalone) | duplicate of above | — | — |
| **Grantmaker.zip, Hammasibirda.zip (`I.zip`), XostingMaker.zip (`Maker xosting.zip`)** | **Password-protected; not analyzed** | — | — |

In total there were 307 PHP files, 236 of them unique, about 20 MB of source. Roughly 200 of them are child-bot templates, such as "SpecialSMM", "Obunachi", "Pul bot", "Kino bot", "Quron bot", "Logo bot", "AvtoNakrutka", "Udar Maker", "Pubg Savdo", "Namoz vaqti", "Open Budget" and "Join Hider".

The code shows three lineages:
1. **RiseBuilder family**: RiseBuilder, BG_BuilderBot and Micro_Builder. Uses MySQL for money and bot records, and flat files for everything else.
2. **CreateMaker / "Konstruktor" family**: CreateMaker, MakerBot, KonstruktorBot, LiteBuilder, Newedit, neyasc and grand_earn. Almost entirely flat files under `foydalanuvchi/<owner_id>/<bot_username>/`.
3. **VipBuilder / robot family**: VipBuilder, robot and goldbuilder. Flat files with one hard-coded `if` block per template. goldbuilder adds a "PHP market", games and a VIP tier.

The other code is SMM/number-reseller products (ShowSMS, smmapibot, UzbekGrams). The builders sell these as templates.

## 2. How they work

### 2.1 Runtime model
- Each builder is **one huge PHP script** (3–11k lines) set as a Telegram webhook. Every update runs the whole file from the top. It is a flat sequence of `if($text == "…")`, `if($data == "…")` and `if($step == "…")` blocks, and many of them end with `exit()`.
- The bot token is hard-coded with `define('API_KEY', '<token>')`. Every API call is a blocking `curl` or `file_get_contents("https://api.telegram.org/bot$tok/…")`.
- `error_reporting(0)` is set everywhere, so failures are silent.
- **FSM state** is stored as a file per user: `step/<chat_id>.step`, holding strings like `bots=<type>=<price>=<days>`. Some forks run `deleteFolder("step")` at midnight.

### 2.2 Common menu structure (Uzbek UI, sometimes RU)
Main menu: `📱 Kabinet` · `💵 Pul ishlash` (earn money / referrals) · `➕ Yangi bot ochish` (create bot) · `🛠 Botlarni boshqarish` / `⚙ Botlarni sozlash` (manage bots) · `💵 To'lovlar` (payments) · `📋 Ma'lumotlar` (info/rules) · `☎️ Murojaat` (support) · sometimes `🛒 Bot do'koni` (shop), `🎮 O'yinlar` (games), `🏆 Konkurs` (referral contest), `🎟 Promokod`.

The admin panel (`/panel`, `🗄 Boshqaruv`) has:
- statistics
- broadcasts (copy or forward)
- user lookup with balance +/-, ban and unban
- required-subscription channels (`majburiy obuna`)
- wallets (Payme/Click/Uzcard/Humo/Qiwi/Payeer card numbers stored in `.txt`)
- button and text editing, prices per template, referral reward and daily bonus settings
- template categories (`AdKat` / `AdBot`), adding admins, "auto-update" of child bots

### 2.3 Bot creation flow (the same in all lineages)
1. The user opens a category and picks a template. The callback data carries the price, e.g. `bots=<type>=<price>=<daily>=<list>=<cat>` or `CreateBot=smm=6000=300=nakbot`.
2. The builder checks the balance (`kabinet.pul >= price`) and sets the step to "awaiting token".
3. The user sends a token. The only validation is `mb_stripos($tx, ":")`.
4. The builder **copies the template PHP source** and runs `str_replace("API_TOKEN", $token)` and `str_replace("ADMIN_ID", $owner)` on it. CreateMaker uses `LITE_TOKEN` / `LITE_ID`.
5. It writes the result into a **publicly served directory**, e.g. `bots/<username>/index.php` or `foydalanuvchi/<owner>/<username>/<type>.php`.
6. It calls `setWebhook?url=https://$_SERVER[SERVER_NAME]/…/<file>.php` with a GET request and no `secret_token`.
7. It records the bot in MySQL (`kunlik`: username, type, **plaintext token**, created, daily price, days left, auto-update) and/or in `baza/<owner>/bots.txt`.
8. It deducts the price with a separate read-then-write `UPDATE`.

Every child bot is a full copy of the code. "Auto-update" (`⬆️ Avto yangilash`) re-runs `str_replace` over the template and overwrites every child file.

### 2.4 Billing / subscriptions
- Bots are rented daily. `kunlik.kun` is the number of days left, and there are packages for 1/3/7/10/31 days. Creating a bot gives 31 days free in RiseBuilder.
- The day counter goes down inside the request handler: `if($soat == "00:00") { …UPDATE kun = kun-1… }`. It only runs if some user happens to send a message during that minute, and then it runs **once per update** in that minute.

### 2.5 Payments
- **Manual**: the bot shows a card number from `tizim/*.txt`, the user taps "✅ To'lov qildim" and sends a receipt, and the admin credits the balance by hand.
- **Payme "auto"**: the bot uses an **unofficial, scraped consumer API** (`payme.uz/api/p2p.create`, `cheque.get`) with spoofed device headers. This is usually reached through a third-party proxy host that receives the merchant's card ID and a password **in the query string**. The bot then credits the `amount` read back from the **callback data**.
- **Payeer**: the user sends a transaction ID. The bot calls a local `history.php` and checks the recipient, the comment (= chat id) and the currency. Used receipt IDs go into `payeer/chek.txt` and are checked with a substring search.
- **Qiwi / Click / Uzcard / Humo / Paynet**: mostly display-only card numbers, so manual.
- **Telegram Stars** (`sendInvoice`, `pre_checkout_query`) appears only in ShowSMS, the most modern codebase in the set.

### 2.6 Database schemas (where MySQL is used)
All columns are `varchar(100)`, including money. There are no foreign keys, no indexes beyond the auto-increment id, and no unique constraints.
```
user_id(id, user_id, refid, gmail, reg)
kabinet(id, user_id, pul, pul2, odam, ban)        -- balance, total deposited, referrals, ban flag
api(id, user_id, api)                              -- per-user API key
kunlik(id?, user_id, useri, turi, tokeni, vaqti, narxi, kun, avto)  -- child bots (token in plaintext)
card(id, user_id, cc, fc)   status(id, user_id, status, kun)
game_dice(dice_id, owner, member, rate, score1, score2, status)
```
ShowSMS is the exception: `users(user_id, balance DECIMAL, diamond, referal, status, api_key, hash_key, date)`, plus orders/services tables and cron endpoints.

### 2.7 Other features seen
- Referrals: `/start RISE<id>`, with a reward on join or after a required-subscription check.
- Daily bonus, promo codes, gift codes, internal transfers between users, dice games with stakes, referral contests (top-10/20).
- Leaderboards, multi-language (UZ/RU), an inline "PHP market" selling template source (goldbuilder `🔒 Bot kodi` sends `.php` files), and a VIP/premium tier with template discounts.
- SMM reseller integration (`smmapibot`): a services/categories JSON cache, order placement and status checks against an upstream SMM panel API, and user API keys.

## 3. Architectural flaws and vulnerabilities

### 3.1 Critical security
1. **SQL injection everywhere.** User input goes straight into SQL with no escaping. There are 0 uses of prepared statements or `real_escape_string` across 57 MySQL files. Examples:
   - `/start RISE<payload>` → `UPDATE kabinet SET pul = $a WHERE user_id = $refid`
   - the transfer flow: `WHERE user_id = $text`
   - anything in `$step` or bot names
2. **Negative-amount transfer.** `if($text >= "0")` is a *string* comparison and the amount is never cast to an integer. Sending a negative amount moves money *from* the recipient *to* the sender.
3. **Client-trusted prices and amounts.** The price for creating a bot and the Payme `amount` credited after `checkout=` both come from `callback_data`. Modified clients can send arbitrary callback data, so users can get bots for free or credit arbitrary sums.
4. **Double-spend and race conditions.** Balances are updated with a read, then arithmetic in PHP, then a write, with no transaction or row lock. The "already used receipt" check is a substring search in a text file that is appended without `flock`.
5. **Tokens and source in the web root.** Child bots live at predictable public URLs such as `/bots/<username>/index.php`, and the token is embedded in the PHP. Tokens are also stored in plaintext in MySQL and `.txt` files. The archives provided contain **19 distinct real tokens in PHP files plus more in 16 data files**, along with DB credentials and wallet data.
6. **Unauthenticated webhooks.** No builder uses `secret_token` or `X-Telegram-Bot-Api-Secret-Token`. Anyone who knows the URL can POST a forged update, e.g. a fake `from.id == admin`, and run admin commands.
7. **Unofficial payment APIs.** The scraped Payme endpoints run through a third-party proxy, with the card ID and password in GET parameters. This is not PCI or merchant compliant, it breaks whenever Payme changes its private API, and the proxy owner sees every transaction.
8. **Path and file injection.** File paths are built from user-controlled strings (`baza/$cid/…`, template names from callback data such as `bot/$turi.php`). With `../` in the callback data, a user can read or overwrite files.
9. **HTML injection.** User first names are put into `parse_mode=HTML` messages without escaping. Only 2 `htmlspecialchars` calls exist in the whole corpus. Messages break, or users can spoof links.

### 3.2 Architecture and reliability
- **God-files**: 3–11k-line scripts with no functions, modules or tests. Each update runs and pattern-matches the entire file, and logic is copy-pasted dozens of times (VipBuilder has about 40 near-identical `setWebhook` blocks).
- **Code-copy multi-tenancy**: every child bot is a separate copy of the template. Bug fixes need "mass auto-update" overwrites, settings are scattered across thousands of `.txt` files, and 2.8k `.id` / 4.8k `.txt` files in a single archive show how bad the file sprawl gets.
- **State in files**: `step/*.step` files with no TTL, no atomicity and no locking. Bulk deletes at midnight wipe in-progress flows.
- **Time-based jobs inside request handlers**: subscription expiry and "auto" tasks only run if a message arrives in the exact minute, and they repeat for every update in that minute. There is no real scheduler.
- **Blocking broadcasts**: `while(fetch) { copyMessage }` runs inside the webhook request, with no rate limiting (Telegram allows about 30 msg/s), no retries and no 429 handling. PHP and webhook timeouts kill it partway, and Telegram then retries the update, which **duplicates the broadcast**.
- **Required-subscription check**: one `getChatMember` call per channel on *every* message, with no caching (580 call sites).
- **Weak data model**: money stored as `varchar`, no constraints, no ledger or audit trail. A bot is identified by its username, so renaming breaks the link and re-using a username collides.
- **Token change and ownership**: changing a token runs `str_replace($oldToken, $newToken)` over the source. There is no check that the new token belongs to the same bot.
- **No observability**: errors are silenced, there are no logs or metrics, and API results are ignored or `var_dump`ed.
- **Hard-coded hosts**: `$_SERVER['SERVER_NAME']` and paths like `/RiseBuilder/…` and `/ViPBuilder/prouser/…` are baked in. The case mismatch `VipBuilder` vs `ViPBuilder` appears in the same codebase.
- **Licensing and provenance**: most files are forks of one another with credits swapped around. Several include obfuscated or encrypted archives.

## 4. What eBuilder should do differently (design implications)

| Problem in competitors | eBuilder approach |
|---|---|
| One PHP copy per child bot | **One multi-tenant runtime.** Every child bot shares the same code. `/webhook/{bot_id}` routes to a per-bot Aiogram `Bot` and a template-specific `Router`, and config is a DB row. Updates ship to all bots instantly. |
| Token in URL / file / plaintext | Webhook path uses an opaque ID or a hash of the token, plus a per-bot **`secret_token`** checked on every request. Tokens are encrypted at rest (Fernet/AES-GCM, key from env). |
| Raw SQL strings | SQLAlchemy 2.0 async + asyncpg (parameterized), Alembic migrations, `NUMERIC`/`BIGINT` money, FK + unique constraints. |
| Read-modify-write balances | **Double-entry ledger** (`transactions` table) + `SELECT … FOR UPDATE` / atomic `UPDATE … SET balance = balance - :x WHERE balance >= :x`; idempotency keys for payments. |
| Prices in callback_data | Callback data only carries IDs (Aiogram `CallbackData` factories); price is always read server-side. |
| File-based steps | Aiogram FSM on **Redis** with TTL. |
| Cron-in-handler | Separate worker (arq / APScheduler) for subscription expiry, reminders, broadcasts. |
| Blocking broadcasts | Queue-based broadcaster with rate limiting, 429/`retry_after` handling, blocked-user cleanup, progress report. |
| Per-message getChatMember | Middleware with Redis-cached membership (short TTL). |
| Scraped Payme | Official **Payme Merchant API** / **Click SHOP-API** (signed callbacks), **Telegram Stars** (`XTR`) and manual-receipt flow with admin approval — all behind a `PaymentProvider` interface. |
| HTML injection | `aiogram.utils.formatting` / `html.quote` for all user-provided strings. |
| No observability | Structured logging, health endpoint, Sentry-ready hooks. |
| Hard-coded hosts | Settings via `pydantic-settings` / `.env`; domain `ebuilder.uz` configured once. |

**Templates to ship first** (most common across competitors):
- Referral / "Pul bot"
- Required-subscription (Obunachi)
- Kino (movie code) bot
- Feedback / Aloqa bot
- SMM reseller (via an upstream panel API)
- Join-hider / group guard (Posbon)
- Quiz / Online test
- Shop / Savdo

Each template is a self-contained Python plugin with a typed config schema.

## 5. Notes for the build phase
- `CLAUDE.md` (the referenced Clean Architecture guidelines) **does not exist** in the project yet. It must be provided, or the conventions agreed, before the build.
- `references/` contains live third-party tokens and credentials. It must be **excluded from git** (`.gitignore`) and never pushed.
- The project directory is not a git repository yet and has no `origin` remote configured.
