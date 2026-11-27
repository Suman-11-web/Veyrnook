# Veyrnook

Veyrnook is a Django multi-seller marketplace. Shoppers browse independent shops and buy individual product options. Sellers manage stock, fulfilment, payments, and returns. The platform owner reviews seller applications and payment references. The responsive storefront uses raised and inset surfaces, product photography, keyboard-accessible controls, and reduced-motion support.

## Start locally with SQLite

Use Python 3.10 or later. For this checkout, the prepared virtual environment uses Python 3.12.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Open [the local storefront](http://127.0.0.1:8000/). Django creates the SQLite database at `instance/veyrnook.sqlite3`. Set `SQLITE_PATH` to choose another file. The original Flask data file is `instance/bizmate.db`.

### Bring your existing shop across

On a **freshly migrated destination**, run the importer before creating an owner, creating listings, or loading sample data.

```sh
python manage.py import_legacy instance/bizmate.db
```

The command reads a consistent SQLite snapshot, preserves record IDs and order references, imports account credentials and product options, then resets database sequences. It runs in one destination transaction, rejects a populated destination, and accepts either Django database backend. Existing shoppers and staff can use their previous passwords. Sign in again to start a Django session. Copy `static/uploads/` with the database when moving imported product photos and seller QR images to another host.

### Start a fresh shop or try the catalog

On an empty installation, create the first owner interactively with `python manage.py create_owner`. On an imported installation, use the existing owner. If the only appropriate account is already a seller and no owner exists, `python manage.py promote_owner --email seller@example.com` offers the original promotion workflow.

For local testing, `python manage.py seed_demo` adds four purchasable sample products to a dedicated sample shop. Run it after an import if you want both datasets. Running it again preserves existing stock and orders. It creates no login password or sample orders. The sample command is disabled in production.

## Choose the database

| Environment | Configuration | Result |
| --- | --- | --- |
| Local development and tests | Default, or `DB_ENGINE=sqlite` | SQLite with transactional writes |
| Local PostgreSQL verification | `DB_ENGINE=postgresql` and `DATABASE_URL` or `PGDATABASE` | The same models, migrations, and checkout on PostgreSQL |
| Deployment | `DJANGO_ENV=production`, PostgreSQL connection, secret, and allowed hosts | PostgreSQL with HTTPS and secure cookies |

Either supply a URL such as `postgresql://USER:PASSWORD@HOST:5432/DBNAME?sslmode=require` with URL-encoded credentials, or set `PGDATABASE`, `PGUSER`, `PGPASSWORD`, `PGHOST`, `PGPORT`, and optionally `PGSSLMODE`. PostgreSQL 14 or later works with Django 5.2. Use the TLS settings supplied by your database provider. An invalid backend or incomplete production configuration stops startup.

Changing the connection selects a different database. Run `python manage.py migrate` on each new target. To bring the **Flask records** directly to PostgreSQL, run `import_legacy` against the freshly migrated PostgreSQL database. To move an **existing Django shop** between backends, pause writes, take backups, and transfer the commerce records into a fresh target:

```sh
# Run with the source SQLite environment active.
python manage.py dumpdata commerce --output /private/path/commerce.json

# Set the destination PostgreSQL environment before running these.
python manage.py migrate
python manage.py loaddata /private/path/commerce.json
```

Keep fixtures private because they contain customer data and password hashes. Fixtures also include any local sample shop you installed. Transfer the corresponding product photos and seller QR files. Verify seller counts, order totals by currency, and images before switching traffic.

## Deploy on a Python host

Use the variables in [.env.example](.env.example) in your hosting environment. For a local shell, export each value or use `set -a; . ./.env; set +a` with a trusted shell-compatible file. Django reads environment variables at process startup.

1. Set `DJANGO_ENV=production`, a random `DJANGO_SECRET_KEY` of at least 50 characters, `DJANGO_ALLOWED_HOSTS`, and the PostgreSQL connection.
2. Set `DJANGO_CSRF_TRUSTED_ORIGINS` if needed for your HTTPS origin. Set `DJANGO_TRUST_PROXY_SSL=1` only behind a trusted proxy that strips client-supplied forwarding headers and sets its own.
3. Mount persistent storage at `DJANGO_MEDIA_ROOT` and configure the web server to serve its files under `/media/`. WhiteNoise serves collected static assets, including existing imports under `/static/uploads/`.
4. Install dependencies and run the release commands below. Point your HTTPS reverse proxy at Gunicorn.

```sh
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py check --deploy
gunicorn veyrnook.wsgi:application --bind 0.0.0.0:8000
```

## Marketplace workflows

| Area | Entry point | Capabilities |
| --- | --- | --- |
| Discovery | `/`, `/marketplace` | Editorial collections, product search, category and currency filters, price and rating sorts, seller storefronts, and wishlists |
| Shopping | `/cart`, `/buy/<product-id>` | Variant stock, seller coupons, delivery PIN checks, cash on delivery, and seller-owned manual UPI |
| After purchase | `/profile`, `/track/<order-reference>` | Private receipts, courier tracking, buyer messages, returns, and reviews for delivered purchases |
| Sellers | `/register`, `/login`, `/seller/dashboard` | Plans, draft/publish inventory, image uploads, option SKUs, CSV imports, stock thresholds, order updates, packing slips, returns and expenses |
| Reporting | `/seller/reports`, `/seller/assistant` | Currency-specific sales and expenses, seller-scoped CSV exports, and business insights based on store data |
| Owners | `/owner/dashboard` | Review applications and paid-plan UTRs, assign plans, suspend or reactivate shops, and review audit events |

Checkout creates one order per seller and currency. A signed, time-limited quote fixes the bag and prices shown to the shopper. Each submission validates stock and payment details again. Stock, orders, and coupon usage commit together. Repeating a successful submission returns the existing receipt. Cancellation restores inventory, and reopening requires available stock.

The initial plans are Free (25 active products), Business (₹299/month), and Pro (₹699/month). Replace or verify `static/images/qr.jpeg` with the platform owner's enrollment QR before accepting paid applications. Each seller configures their own UPI details for INR orders. Sellers verify transfers, record refunds, and enter shipping updates manually. Email/SMS, card processing, recurring billing, live carrier rates, and postage purchase require external providers.

## Verify

```sh
python manage.py check
python manage.py makemigrations commerce --check --dry-run
python manage.py test
```

Run the same suite with PostgreSQL selected to exercise row-level locking and the concurrent last-unit purchase test. Django creates a separate test database. The PostgreSQL test role needs permission to create and drop that test database.
