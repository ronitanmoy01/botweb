# Admin Scripts

Run from the repository root with `uv run python -m app.scripts.<name>`.

## Create Admin

Create the first super admin account:

```bash
uv run python -m app.scripts.create_admin
```

Interactive: prompts for email and password twice, validates the email and enforces the password policy, and refuses to touch an email that already exists. Run it once after migrations on a fresh database.

## Add Points

Credit points to a user by email:

```bash
uv run python -m app.scripts.add_points user@example.com 100 "Contest winner"
uv run python -m app.scripts.add_points user@example.com 50 "Manual adjustment"
```

The reason is optional (defaults to "Manual credit"). The script:
- Credits the amount through the points ledger (`manual_adjustment` reason) to the user's `points_balance`
- First fixes an over-reserved balance: if `points_reserved` exceeds `points_balance`, reserved is reduced so the new points are actually spendable
- Uses a unique timestamp-based idempotency key per run, so each invocation credits once
- Prints the final balance, reserved, and available amounts

## Import IMDb

Import movies and series from IMDb:

```bash
uv run python -m app.scripts.import_imdb https://www.imdb.com/title/tt6751668/
uv run python -m app.scripts.import_imdb tt6751668 tt0944947
```

Each title is fetched with the bundled `imdb_v2.py` GraphQL scraper and saved as published. A title with the same name and release year that already exists is skipped, so re-running is safe. The admin panel's "Import from IMDb" action uses the same scraper.

## Seed Taxonomies

Create the default genres, categories, languages, and countries:

```bash
uv run python -m app.scripts.seed_taxonomies
```

Existing names are skipped, so it is safe to run more than once.
