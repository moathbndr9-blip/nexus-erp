# NexusERP — Business Command Center

A full-stack operations platform for small and growing businesses. Manage inventory, sales, purchasing, customers, suppliers, expenses, stock movements and operational reporting from one responsive workspace.

## Why this project is different

NexusERP is not a static dashboard. Core business actions update related records in one database transaction: a sale validates available stock, creates an invoice and sale lines, deducts inventory, records stock movements and writes an audit event. A purchase receipt increases stock and records the corresponding movement. Failed sales do not partially change stock.

## Feature set

- **Operations dashboard:** month-to-date sales, expenses, net cash movement, sales trend, recent invoices and low-stock alerts.
- **Inventory:** SKU-based product catalogue, cost/selling prices, opening stock, reorder thresholds, stock adjustments and product archiving.
- **Sales:** multi-item invoices, optional customer, discounts, tax calculation, stock validation and CSV export.
- **Purchasing:** receive stock from suppliers, update cost prices and maintain stock movement history.
- **CRM:** customer and supplier directories.
- **Expenses:** categorized operating expenses with dates.
- **Reports:** revenue, cost of goods sold, gross profit, expenses, net after expenses and top products.
- **Audit trail:** records key business actions with user, entity and timestamp.
- **Security basics:** password hashing with PBKDF2-HMAC-SHA256, signed expiring sessions, HttpOnly session cookie, SameSite cookies, CSRF double-submit checks and role checks for privileged operations.
- **Quality:** API tests, Docker packaging, OpenAPI docs and GitHub Actions CI.

## Stack

- Python 3.12+
- FastAPI + Pydantic v2
- SQLAlchemy 2
- SQLite by default; PostgreSQL-compatible database URL supported
- Vanilla JavaScript, responsive CSS and semantic HTML
- Pytest + FastAPI TestClient

## Quick start

```bash
cd nexus-erp
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`.

Development demo account:

- Email: `admin@nexus.local`
- Password: `ChangeMe123!`

The demo account and sample catalogue are seeded automatically when `APP_ENV` is not `production`. Change the credentials and secret before exposing the application to a network.

## Run tests

```bash
python -m pytest -q
```

## Docker

Set the required production environment variables, then run:

```bash
export NEXUS_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export NEXUS_ADMIN_EMAIL="owner@example.com"
export NEXUS_ADMIN_PASSWORD="use-a-long-unique-password"
docker compose up --build
```

For production, mount persistent storage and use PostgreSQL for multi-user workloads. Set `NEXUS_DATABASE_URL` to a SQLAlchemy PostgreSQL URL and keep secrets outside source control. The container creates the first owner account from `NEXUS_ADMIN_EMAIL` and `NEXUS_ADMIN_PASSWORD` if it does not already exist.

## API documentation

With the server running, visit:

- `/docs` — interactive Swagger UI
- `/redoc` — ReDoc API reference
- `/api/health` — health check

## Main API routes

| Method | Route | Purpose |
|---|---|---|
| GET | `/api/dashboard` | Dashboard metrics and alerts |
| GET/POST | `/api/products` | List and create products |
| PUT/DELETE | `/api/products/{id}` | Update or archive a product |
| GET/POST | `/api/customers` | Customer directory |
| GET/POST | `/api/suppliers` | Supplier directory |
| GET/POST | `/api/sales` | List sales and create invoices |
| GET/POST | `/api/purchases` | List purchases and receive stock |
| GET/POST | `/api/expenses` | Expense ledger |
| GET | `/api/stock/movements` | Inventory movement ledger |
| GET | `/api/reports/summary` | Profit and sales summary |
| GET | `/api/export/sales.csv` | Download sales CSV |
| GET | `/api/audit` | Audit history (owner/manager) |

## Important accounting note

The reports are operational summaries, not statutory financial statements. Gross profit uses the product's current recorded cost price for sold units. For formal accounting, historical cost layers, returns, payment reconciliation, tax rules and period locking should be added before production use.

## Security and production checklist

- Replace the development secret and demo credentials.
- Use HTTPS and set `APP_ENV=production` so secure cookies are enabled.
- Use PostgreSQL and managed backups for production.
- Add rate limiting, password reset, MFA and centralized secrets management before public deployment.
- Review applicable privacy, tax and data-retention requirements.

## License

MIT — see `LICENSE`.

## Project structure

```text
nexus-erp/
├── app/
│   ├── main.py          # FastAPI routes and application factory
│   ├── models.py        # SQLAlchemy data model
│   ├── schemas.py       # Request validation and response schemas
│   ├── security.py      # Password hashing and signed sessions
│   ├── services.py      # Atomic sales/purchase workflows and analytics
│   ├── cli.py           # Production owner bootstrap
│   └── static/          # Responsive browser application
├── tests/test_api.py
├── Dockerfile
├── docker-compose.yml
└── requirements.txt
```
