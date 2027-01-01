# AutoProof API gateway

FastAPI backend for licensed Russian vehicle-history data providers. Provider credentials stay on the server and are never embedded in the Android app.

## Local run

```bash
cd server
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
# Fill config.json (avc_token) before starting the server.
uvicorn main:app --host 0.0.0.0 --port 8000
```

- `GET /health` — service/provider configuration status.
- `GET /api/v1/provider/report-types` — contracted account's available report types.
- `GET /api/v1/provider/balance` — remaining quota for configured report type.
- `POST /api/v1/check` — live report by exactly one VIN or Russian plate.

Example:

```json
{"vin":"XW8ZZZ61ZJG000000"}
```

## Provider onboarding (required for live data)

1. Apply for a business integration account: https://avtocod.ru/for-business-cooperation-integrators
2. Sign the agreement and obtain the service UID, password, domain and `report_type_uid`.
3. Confirm the permitted data fields, end-user resale/redistribution rights, price per report, quotas, caching and retention terms.
4. Configure `config.json`, deploy on HTTPS and run a paid/authorized test request.

Official API documentation:
- https://b2bapi.avtocod.ru/docs/about/overview
- https://b2bapi.avtocod.ru/docs/using-api/authentification
- https://b2bapi.avtocod.ru/docs/using-api/report

The connector follows the published AR-REST authentication, report type discovery, report generation and report polling flow. It does not bypass CAPTCHAs or scrape private portals.

## Before public commercial launch

This backend is an integration gateway, not yet a production-ready public service. Add customer authentication (e.g. Firebase Auth/App Check or equivalent), server-side payment verification, per-user quotas/rate limits, persistent report storage with encryption, audit logs, abuse monitoring, backups, privacy/consent flows and a secrets manager. Never expose an unauthenticated report-generation endpoint to the public internet: an attacker could spend the provider balance.

For Russian personal-data processing, obtain legal review of 152-FZ applicability, data localization, operator notification and retention/deletion obligations. Deploy data stores and primary collection infrastructure in Russia if required by the applicable law and business model.

## Important

A successful API response may still be partial. A missing source record is not proof that the corresponding event never happened. The app must display source state, check date and provider attribution, and avoid declaring a vehicle legally or technically clean.

## Automated checks

```bash
python -m unittest discover -s tests -v
```


## Конфигурация без .env (версия 1.0.2)
Укажите API-ключ в `server/config.json`, поле `avc_token`. Docker Compose монтирует этот файл в `/app/config.json`. `.env` не требуется. Для локального запуска Python читает `config.json` рядом с `main.py`. Не добавляйте заполненный config.json в публичные репозитории и архивы.
