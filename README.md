# Expense Tracker API

A RESTful expense management backend built with FastAPI, asynchronous SQLAlchemy 2.0, Pydantic v2, PostgreSQL, Alembic and Redis.

## Features

- JWT authentication and refresh-token rotation.
- Redis-backed login rate limiting.
- User-owned expense and category management.
- Expense pagination and ownership enforcement.
- Idempotent expense creation.
- Optimistic concurrency control using ETags.
- Category budgets and budget alerts.
- Transactional outbox and notification processing.
- Asynchronous CSV imports with background workers.
- Import status tracking, duplicate-file detection and row-level error reporting.
- Receipt uploads using S3-compatible presigned URLs.
- Receipt signature validation and cleanup handling.
- Multi-currency monthly reporting.
- Historical PKR, AED, USD and EUR exchange rates.

## Technology stack

- Python 3.11+
- FastAPI
- SQLAlchemy 2.0 (async)
- Pydantic v2
- PostgreSQL
- Alembic
- Redis
- aioboto3
- S3-compatible object storage
- pytest, pytest-asyncio and pytest-cov

## Project structure

```text
app/
  api/v1/endpoints/     API endpoints
  core/                 Configuration and application infrastructure
  db/models/            SQLAlchemy models
  repositories/         Database access
  schemas/              Pydantic schemas
  services/             Business logic
  storage/              Storage abstraction and S3 adapter
  utils/                Shared utilities
  workers/              CSV, outbox and cleanup workers

alembic/                Database migrations
postman/                Postman collection
scripts/                Maintenance and seed scripts
tests/                  Automated tests
```

## Configuration

Create your local environment file:

```bash
cp .env.example .env
```

Set a strong, unique `JWT_SECRET_KEY` and configure database, Redis and S3-compatible storage credentials.

Never commit `.env` or real credentials.

The main configuration variables are:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL async connection |
| `TEST_DATABASE_URL` | PostgreSQL test database |
| `REDIS_URL` | Application Redis connection |
| `TEST_REDIS_URL` | Test Redis database |
| `JWT_SECRET_KEY` | JWT signing secret |
| `S3_ENDPOINT_URL` | S3-compatible endpoint |
| `S3_ACCESS_KEY_ID` | Storage access key |
| `S3_SECRET_ACCESS_KEY` | Storage secret |
| `S3_BUCKET_NAME` | Storage bucket |
| `IMPORT_MAX_FILE_SIZE_BYTES` | Maximum CSV upload size |

## Local setup

Create and activate a virtual environment:

```bash
python3.11 -m venv venv
source venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Start PostgreSQL, Redis and an S3-compatible service using the supplied Docker Compose configuration:

```bash
docker compose up -d
```

Apply migrations:

```bash
alembic upgrade head
```

Start the API:

```bash
uvicorn app.main:app --reload
```

API documentation:

- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

## Database migrations

Check the current migration:

```bash
alembic current
```

List migration heads:

```bash
alembic heads
```

Apply migrations:

```bash
alembic upgrade head
```

Create a migration after a model change:

```bash
alembic revision --autogenerate -m "describe_schema_change"
```

Review generated migrations before applying them.

## Exchange-rate data

The application stores exchange rates as USD value per one unit of currency.

For example:

- USD: `1.00000000`
- AED: approximately `0.272...`
- PKR: approximately `0.00...`
- EUR: approximately `1.0...`

Historical rates are seeded using the CurrencyFreaks historical rates endpoint.

Run:

```bash
python -m scripts.seed_exchange_rates --days 90
```

The seeder inserts rates for PKR, AED, USD and EUR and avoids duplicate currency/date records.

Data source: https://open-rates.currencyfreaks.com/

## Running tests

Tests use PostgreSQL and Redis. Configure the test database and Redis before execution.

Run the complete suite:

```bash
pytest
```

Run with coverage:

```bash
pytest --cov=app --cov-report=term-missing --cov-report=xml
```

The assessment coverage target is at least 85%.

## CSV imports

CSV imports are submitted through the expense import API.

The worker processes records in bounded batches instead of loading the entire CSV into application memory.

Import processing includes:

- File-size and header validation.
- SHA-256 duplicate-file detection.
- User/category ownership validation.
- Row-level data validation.
- Transactional expense and budget processing.
- Batch checkpoints for retry safety.
- Error-report generation.
- Import job status tracking.

## Receipt storage

Receipt operations use an S3-compatible object storage service.

The implementation supports:

- Presigned upload URLs.
- Upload confirmation.
- File signature validation.
- Presigned download URLs.
- Receipt deletion and cleanup processing.

The application validates file signatures rather than relying only on supplied filenames or MIME types.

## Deployment notes

For AWS deployment:

1. Run the API in ECS Fargate or another container orchestration environment.
2. Use Amazon RDS for PostgreSQL.
3. Use ElastiCache for Redis.
4. Use a private S3 bucket for receipt and import objects.
5. Store credentials in AWS Secrets Manager.
6. Use IAM roles instead of hard-coded AWS credentials.
7. Run database migrations as a controlled deployment step.
8. Run background workers separately from API processes.
9. Configure CloudWatch logs, metrics and alerts.
10. Configure health checks and horizontal API scaling.

## Technical design considerations

### 1. Why use presigned S3 uploads?

Presigned URLs allow clients to upload files directly to object storage without routing large file contents through the API. The API retains control over authorization, object keys, upload constraints and confirmation.

### 2. How would the system handle 20 million expense rows?

Use appropriate composite indexes, cursor pagination, query-plan analysis, database partitioning where justified, read replicas for read-heavy workloads and pre-aggregated reporting data when needed.

Avoid offset pagination for deep pages.

### 3. How can three API servers share state?

Keep application servers stateless. Use PostgreSQL for durable application data, Redis for distributed rate limiting and shared ephemeral state, and S3 for shared object storage.

### 4. How should an outbox backlog of 500,000 events be handled?

Use multiple workers with row-level locking and `SKIP LOCKED`, bounded batches, retry/backoff policies and dead-letter handling. Monitor processing latency and backlog size. Scale workers independently of API instances.

### 5. What simplicity tradeoff is appropriate?

Prefer straightforward, transactional application logic before adding distributed infrastructure. Introduce caching, partitioning, additional workers and more complex deployment patterns when measured traffic and operational requirements justify them.

## AI usage disclosure

AI-assisted development tools were used during implementation and debugging. The resulting code was reviewed and integrated into the project. The implementation is intended to be explainable and maintainable by the author.

## License

This project was prepared as a technical assessment submission.
