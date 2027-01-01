"""AutoProof API gateway for licensed Russian vehicle-history providers.

The API deliberately does not fabricate vehicle facts. It returns provider/source
states and a clear partial-result state when data are unavailable.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import re
import time
import uuid
import sqlite3
import hmac
import json
from pathlib import Path
from datetime import datetime, timezone
from contextlib import contextmanager
from typing import Any, Optional

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, model_validator

APP_VERSION = "1.0.2"
CONFIG_PATH = Path(__file__).with_name("config.json")
try:
    _FILE_CONFIG = json.loads(CONFIG_PATH.read_text(encoding="utf-8")) if CONFIG_PATH.exists() else {}
except (OSError, ValueError):
    _FILE_CONFIG = {}

def setting(name: str, default: str = "") -> str:
    """Environment overrides local server config; secrets never belong in Android."""
    env_value = os.getenv(name)
    if env_value is not None and env_value.strip():
        return env_value.strip()
    value = _FILE_CONFIG.get(name.lower(), default)
    return str(value).strip() if value is not None else default

BASE = setting("AUTOCODE_BASE_URL", "https://b2bapi.avtocod.ru/b2b/api/v1").rstrip("/")
UID = setting("AUTOCODE_UID")
PASSWORD = setting("AUTOCODE_PASSWORD")
REPORT_TYPE = setting("AUTOCODE_REPORT_TYPE_UID")
TOKEN_TTL = max(30, min(int(setting("AUTOCODE_TOKEN_TTL", "300")), 3600))
POLL_INTERVAL = max(1, int(setting("AUTOCODE_POLL_INTERVAL", "5")))
POLL_ATTEMPTS = max(1, min(int(setting("AUTOCODE_POLL_ATTEMPTS", "18")), 60))
AVC_BASE = setting("AVC_BASE_URL", "https://api.avtovincod.ru").rstrip("/")
AVC_TOKEN = setting("AVC_TOKEN")
CONTACTS_DB = setting("CONTACTS_DB", "/app/data/contacts.db")
CONTACTS_ENCRYPTION_KEY = setting("CONTACTS_ENCRYPTION_KEY")
CONTACTS_HASH_KEY = setting("CONTACTS_HASH_KEY")
TELEGRAM_BOT_TOKEN = setting("TELEGRAM_BOT_TOKEN")
TELEGRAM_BOT_USERNAME = setting("TELEGRAM_BOT_USERNAME").lstrip("@")
TELEGRAM_WEBHOOK_SECRET = setting("TELEGRAM_WEBHOOK_SECRET")
WHATSAPP_VERIFY_TOKEN = setting("WHATSAPP_VERIFY_TOKEN")
WHATSAPP_APP_SECRET = setting("WHATSAPP_APP_SECRET")
WHATSAPP_ACCESS_TOKEN = setting("WHATSAPP_ACCESS_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = setting("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_PUBLIC_NUMBER = setting("WHATSAPP_PUBLIC_NUMBER")
WHATSAPP_GRAPH_VERSION = setting("WHATSAPP_GRAPH_VERSION", "v23.0")

app = FastAPI(title="AutoProof API", version=APP_VERSION)


class CheckRequest(BaseModel):
    vin: Optional[str] = Field(default=None, min_length=17, max_length=17)
    plate: Optional[str] = Field(default=None, min_length=6, max_length=12)

    @model_validator(mode="after")
    def exactly_one_identifier(self):
        if bool(self.vin) == bool(self.plate):
            raise ValueError("Укажите только один идентификатор: VIN или госномер")
        return self



FREE_SOURCES = [
    {"id": "gosuslugi", "name": "Госуслуги / Госуслуги Авто", "url": "https://www.gosuslugi.ru/", "checks": ["регистрационные сведения", "ДТП", "розыск и ограничения — в рамках доступной услуги"], "mode": "manual", "note": "Потребуется вход в подтверждённую учётную запись; публичный API для сторонних приложений не заявлен."},
    {"id": "pledge", "name": "Реестр залогов ФНП", "url": "https://www.reestr-zalogov.ru/search/index", "checks": ["уведомления о залоге движимого имущества"], "mode": "manual", "note": "Выполните поиск по VIN и при необходимости запросите нотариальную выписку."},
    {"id": "fssp", "name": "Банк данных ФССП", "url": "https://fssp.gov.ru/iss/ip", "checks": ["исполнительные производства продавца"], "mode": "manual", "note": "Проверяется продавец/собственник, а не история автомобиля по VIN. Нужны законно полученные данные продавца."},
    {"id": "fedresurs", "name": "Федресурс", "url": "https://fedresurs.ru/", "checks": ["публикации о банкротстве и лизинге"], "mode": "manual", "note": "Поиск по лицу или организации; не является полной историей автомобиля."},
    {"id": "taxi", "name": "ФГИС Такси (информационный портал)", "url": "https://fgis-taxi.ru/", "checks": ["поиск действующего разрешения такси по номеру или VIN"], "mode": "manual", "note": "Сайт прямо указывает, что ресурс не является государственным; используйте только как дополнительную подсказку и перепроверяйте результат."},
    {"id": "rsa", "name": "РСА — проверка ОСАГО", "url": "https://dkbm-web.autoins.ru/dkbm-web-1.0/policyInfo.htm", "checks": ["сведения о полисе ОСАГО"], "mode": "manual", "note": "Потребуются данные, запрашиваемые самим сервисом."},
]


@app.get("/api/v1/free-check")
async def free_check(vin: str = Query(..., min_length=17, max_length=17)):
    """Free VIN decoding plus official Russian source links. Not a full history report."""
    normalized = vin.strip().upper()
    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", normalized):
        raise HTTPException(422, "Некорректный VIN: 17 символов, без I, O и Q")

    decoded: dict[str, str] = {}
    decoder_status = "unavailable"
    decoder_note = (
        "Бесплатный декодер NHTSA ориентирован на автомобили, предназначенные для рынка США. "
        "Для российских, европейских и ряда импортных автомобилей результат может быть неполным или отсутствовать."
    )
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=8.0)) as client:
            response = await client.get(
                f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{normalized}",
                params={"format": "json"},
                headers={"Accept": "application/json", "User-Agent": f"AutoProof/{APP_VERSION}"},
            )
            response.raise_for_status()
            payload = response.json()
        rows = payload.get("Results") or []
        if rows and isinstance(rows[0], dict):
            row = rows[0]
            fields = {
                "Make": "Марка", "Model": "Модель", "ModelYear": "Год модели",
                "BodyClass": "Тип кузова", "VehicleType": "Тип ТС",
                "PlantCountry": "Страна производства", "EngineCylinders": "Цилиндры",
                "DisplacementL": "Объём двигателя, л", "FuelTypePrimary": "Топливо",
                "DriveType": "Привод", "TransmissionStyle": "Трансмиссия",
            }
            decoded = {label: str(row.get(key)).strip() for key, label in fields.items() if row.get(key) not in (None, "", "Not Applicable")}
            decoder_status = "decoded" if decoded else "no_data"
    except (httpx.HTTPError, ValueError, KeyError):
        decoder_status = "unavailable"
        decoder_note += " Сервис декодирования временно не ответил."

    return {
        "provider": "AutoProof Free Sources",
        "vin": normalized,
        "decoder": {"provider": "NHTSA vPIC", "status": decoder_status, "data": decoded, "url": "https://vpic.nhtsa.dot.gov/api/", "note": decoder_note},
        "sources": FREE_SOURCES,
        "history_report_available": False,
        "notice": "Это бесплатная предварительная проверка и набор ссылок на государственные и дополнительные источники, а не полный отчёт об истории автомобиля. Ссылки открывают сайты источников; результаты этих сайтов не загружаются автоматически в AutoProof.",
    }


@app.get("/api/v1/free-check-plate")
async def free_check_plate(plate: str = Query(..., min_length=6, max_length=12)):
    """Plate-only workflow. No VIN is requested; returns lawful manual lookup routes."""
    normalized = re.sub(r"[\s-]+", "", plate.strip().upper()).replace("Ё", "Е")
    if not re.fullmatch(r"[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}", normalized):
        raise HTTPException(422, "Введите российский госномер в формате А000АА000")

    sources = [
        {
            "id": "gosuslugi",
            "name": "Госуслуги — проверка транспортного средства",
            "url": "https://www.gosuslugi.ru/600308/1/form",
            "availability": "official_manual",
            "what": "Сведения о транспортном средстве, регистрационные действия, розыск, ограничения, залог и доступные сведения о ДТП.",
            "requirements": "Для поиска по госномеру потребуется номер СТС и подтверждённая учётная запись. VIN вводить не нужно.",
            "note": "AutoProof не входит в аккаунт Госуслуг и не получает результат автоматически. Пользователь выполняет запрос самостоятельно."
        },
        {
            "id": "auto_ru",
            "name": "Авто.ру — история по госномеру",
            "url": "https://auto.ru/history/",
            "availability": "external_manual",
            "what": "Сервис заявляет проверку госномера по истории объявлений и доступным данным о ДТП, залоге, ограничениях, пробеге и эксплуатации.",
            "requirements": "Введите госномер на сайте. По информации Авто.ру, бесплатный отчёт можно получить через связь с продавцом из объявления.",
            "note": "Сторонний сервис; данные зависят от покрытия источников и наличия истории автомобиля на площадке. AutoProof не извлекает отчёт автоматически."
        },
        {
            "id": "bip",
            "name": "BIP — сторонняя проверка по госномеру",
            "url": "https://bip.ru/shtrafy/proverka-avto-po-gos-nomery/",
            "availability": "external_manual",
            "what": "Сервис заявляет бесплатную проверку по госномеру и сведения из открытых источников.",
            "requirements": "Проверка выполняется на сайте BIP.",
            "note": "Это не государственный источник; полноту, актуальность и бесплатность конкретного отчёта нужно проверить на сайте. Публичный API для AutoProof не подтверждён."
        },
        {
            "id": "avtovincod_api",
            "name": "AvtoVinCod — API поиска по госномеру",
            "url": "https://avtovincod.ru/",
            "availability": "automatic_backend_api",
            "what": "AutoProof вызывает подключённые серверные методы AvtoVinCod по госномеру: характеристики, ОСАГО, пробег, такси, каршеринг и фотографии.",
            "requirements": "На сервере должен быть настроен avc_token в server/config.json; запросы могут тарифицироваться.",
            "note": "Результаты запрашиваются автоматически через backend AutoProof. Состав и полнота зависят от покрытия поставщика и доступных методов."
        },
        {
            "id": "taxi_registry_api",
            "name": "API Такси — реестр разрешений",
            "url": "https://www.taxi-reestr.ru/apis",
            "availability": "paid_api_application_required",
            "what": "В документации поставщика показан поиск по госномеру.",
            "requirements": "Доступ по заявке поставщику; запросы тарифицируются.",
            "note": "Кандидат на отдельный автоматический модуль по истории работы в такси; доступ и тариф необходимо согласовать."
        },
        {
            "id": "taxi",
            "name": "ФГИС Такси",
            "url": "https://fgis-taxi.ru/",
            "availability": "external_manual",
            "what": "Дополнительная проверка сведений о разрешениях такси, если поиск по госномеру доступен в интерфейсе.",
            "requirements": "Выполните поиск на сайте.",
            "note": "Дополнительный источник; результат не заменяет проверку по VIN и документам."
        }
    ]
    return {
        "provider": "AutoProof Free Plate Sources",
        "query_type": "GRZ",
        "plate": normalized,
        "vin_required": False,
        "automatic_data_available": False,
        "paid_plate_api_candidates": ["avtovincod_api", "taxi_registry_api"],
        "contact_registration": {
            "telegram_bot_url": f"https://t.me/{TELEGRAM_BOT_USERNAME}" if TELEGRAM_BOT_USERNAME else None,
            "whatsapp_available": bool(WHATSAPP_PHONE_NUMBER_ID and WHATSAPP_ACCESS_TOKEN),
            "whatsapp_link": ("https://wa.me/" + re.sub(r"\D", "", WHATSAPP_PUBLIC_NUMBER) + "?text=START") if WHATSAPP_PUBLIC_NUMBER else None,
            "note": "Владелец может добровольно подключить номер через Telegram-бота или WhatsApp. Телефон показывается только после явного согласия и подтверждения номера каналом. Привязка госномера является само-заявленной, пока не проверена документально."
        },
        "sources": sources,
        "notice": (
            "Проверка запущена только по госномеру, VIN не запрашивался. "
            "Госномер сам по себе не гарантирует идентификацию автомобиля: номер может меняться или быть перевешен. "
            "Для официальной проверки через Госуслуги понадобится СТС. "
            "AutoProof не получает и не имитирует результаты внешних сайтов. Платные API-кандидаты перечислены отдельно и станут автоматическими источниками только после заключения договора и настройки ключей."
        )
    }


def provider_configured() -> bool:
    return bool(UID and PASSWORD and REPORT_TYPE)


def provider_token(now: Optional[int] = None) -> str:
    """Generate AR-REST token according to the provider's published algorithm."""
    if not UID or not PASSWORD:
        raise HTTPException(503, "Поставщик данных не подключён: отсутствуют учётные данные API")
    stamp = int(now if now is not None else time.time())
    age = TOKEN_TTL
    pass_hash = base64.b64encode(hashlib.md5(PASSWORD.encode("utf-8")).digest()).decode("ascii")
    salted = f"{stamp}:{age}:{pass_hash}"
    salted_hash = base64.b64encode(hashlib.md5(salted.encode("utf-8")).digest()).decode("ascii")
    raw = f"{UID}:{stamp}:{age}:{salted_hash}"
    return "AR-REST " + base64.b64encode(raw.encode("utf-8")).decode("ascii")


def validate_identifier(req: CheckRequest) -> tuple[str, str]:
    if req.vin:
        vin = req.vin.strip().upper()
        if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
            raise HTTPException(422, "Некорректный VIN: 17 символов, без I, O и Q")
        return "VIN", vin
    plate = re.sub(r"[\s-]+", "", (req.plate or "").upper()).replace("Ё", "Е")
    # Common Russian private vehicle plate: А000АА 000 / А000АА 00.
    if not re.fullmatch(r"[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}", plate):
        raise HTTPException(422, "Введите российский госномер в формате А000АА000")
    return "GRZ", plate


async def provider_request(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    headers = {
        "Authorization": provider_token(),
        "Accept": "application/json",
        "User-Agent": f"AutoProof/{APP_VERSION}",
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0)) as client:
            response = await client.request(method, f"{BASE}{path}", headers=headers, **kwargs)
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "Поставщик данных не ответил вовремя. Попробуйте позже") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Не удалось связаться с поставщиком данных") from exc

    if response.status_code in (401, 403):
        raise HTTPException(503, "Поставщик отклонил авторизацию. Проверьте договор и API-реквизиты")
    if response.status_code == 429:
        raise HTTPException(503, "Поставщик временно ограничил частоту запросов. Попробуйте позже")
    if response.status_code >= 500:
        raise HTTPException(502, "Внешний поставщик временно недоступен")
    if response.status_code >= 400:
        # Do not expose provider response body, which may contain internal details.
        raise HTTPException(502, f"Поставщик отклонил запрос (HTTP {response.status_code})")
    try:
        payload = response.json()
    except ValueError as exc:
        raise HTTPException(502, "Поставщик вернул ответ в неизвестном формате") from exc
    if not isinstance(payload, dict) or str(payload.get("state", "ok")).lower() == "fail":
        raise HTTPException(502, "Поставщик не смог обработать запрос")
    return payload


async def avc_request(path: str, params: dict[str, str], timeout: float = 90.0) -> dict[str, Any]:
    """Call AvtoVinCod REST API using a server-side Bearer token."""
    if not AVC_TOKEN:
        raise HTTPException(503, "AvtoVinCod не настроен: укажите avc_token в server/config.json")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
            response = await client.get(
                f"{AVC_BASE}/{path.lstrip('/')}",
                params=params,
                headers={"Authorization": f"Bearer {AVC_TOKEN}", "Accept": "application/json", "User-Agent": f"AutoProof/{APP_VERSION}"},
            )
    except httpx.TimeoutException as exc:
        raise HTTPException(504, "AvtoVinCod не ответил вовремя") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Не удалось связаться с AvtoVinCod") from exc
    if response.status_code in (401, 403):
        raise HTTPException(503, "AvtoVinCod отклонил токен или метод не подключён к тарифу")
    if response.status_code == 402:
        raise HTTPException(402, "Недостаточно средств на балансе AvtoVinCod")
    if response.status_code == 429:
        raise HTTPException(503, "AvtoVinCod ограничил частоту запросов")
    if response.status_code >= 400:
        raise HTTPException(502, f"AvtoVinCod вернул HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise HTTPException(502, "AvtoVinCod вернул некорректный JSON") from exc
    if not isinstance(data, dict):
        raise HTTPException(502, "Неожиданный формат ответа AvtoVinCod")
    return data


@app.get("/api/v1/plate-data")
async def plate_data(plate: str = Query(..., min_length=6, max_length=12)):
    """Run AvtoVinCod checks that accept a registration plate directly."""
    normalized = re.sub(r"[\s-]+", "", plate.strip().upper()).replace("Ё", "Е")
    if not re.fullmatch(r"[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}", normalized):
        raise HTTPException(422, "Введите российский госномер в формате А000АА000")
    if not AVC_TOKEN:
        raise HTTPException(503, "AvtoVinCod не настроен: укажите токен в server/config.json на сервере")

    # These methods document plate as a direct identifier. Each may be billed by the provider.
    methods = {
        "brief": ("brief", 45),
        "osago": ("osago", 90),
        "probeg": ("probeg", 90),
        "taxi": ("taxi", 45),
        "sharing": ("sharing", 60),
        "nomerogram": ("nomerogram", 60),
    }
    async def run_one(name: str, path: str, timeout: int):
        try:
            data = await avc_request(path, {"plate": normalized}, timeout=float(timeout))
            return name, {"status": "found" if data.get("success") and (data.get("found", 0) or data.get("records") or data.get("items") or data.get("policies") or data.get("photos") or data.get("response")) else ("completed_no_results" if data.get("success") else "provider_error"), "data": data}
        except HTTPException as exc:
            return name, {"status": "unavailable", "error": exc.detail}
        except Exception:
            return name, {"status": "unavailable", "error": "Источник временно недоступен"}

    results = await asyncio.gather(*(run_one(name, path, timeout) for name, (path, timeout) in methods.items()))
    sections = {name: result for name, result in results}
    billings = []
    for section in sections.values():
        billing = (section.get("data") or {}).get("billing")
        if isinstance(billing, dict):
            billings.append(billing)
    charged = round(sum(float(item.get("charged", 0) or 0) for item in billings), 2)
    return {
        "provider": "AvtoVinCod", "plate": normalized, "status": "partial" if any(v["status"] == "unavailable" for v in sections.values()) else "completed",
        "checks": sections, "billing": {"charged_total": charged, "currency": "RUB", "requests_with_billing": len(billings)},
        "notice": "Запросы выполнены по госномеру без ручного ввода VIN/СТС. Каждый метод может тарифицироваться отдельно; смотрите billing в ответах. Отсутствие записи не доказывает отсутствие события."
    }


@app.get("/api/v1/plate-offers")
async def plate_offers(plate: str = Query(..., min_length=6, max_length=12)):
    """Find public sale-ad history by plate; returns provider data without exposing private contacts."""
    normalized = re.sub(r"[\s-]+", "", plate.strip().upper()).replace("Ё", "Е")
    if not re.fullmatch(r"[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}", normalized):
        raise HTTPException(422, "Введите российский госномер в формате А000АА000")
    result = await avc_request("offers", {"plate": normalized}, timeout=70.0)
    return {
        "provider": "AvtoVinCod",
        "plate": normalized,
        "status": "found" if result.get("success") and (result.get("found", 0) or result.get("records") or result.get("offers") or result.get("items")) else ("completed_no_results" if result.get("success") else "unavailable"),
        "data": result,
        "notice": "Показаны только сведения и ссылки, возвращённые поставщиком из публичных объявлений. Контактные данные отображаются только если площадка законно публикует их и поставщик передаёт их в рамках договора. В остальных случаях откройте исходное объявление и свяжитесь с продавцом через площадку."
    }


@app.get("/api/v1/plate-accidents")
async def plate_accidents(plate: str = Query(..., min_length=6, max_length=12)):
    """Accident lookup initiated by plate: archived VIN records + europrotocol by plate."""
    normalized = re.sub(r"[\s-]+", "", plate.strip().upper()).replace("Ё", "Е")
    if not re.fullmatch(r"[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}", normalized):
        raise HTTPException(422, "Введите российский госномер в формате А000АА000")
    if not AVC_TOKEN:
        raise HTTPException(503, "AvtoVinCod не настроен: укажите avc_token в server/config.json")
    # Europrotocol accepts the plate directly. Archive accident history requires VIN.
    euro_task = avc_request("europrotocol", {"plate": normalized})
    resolve_task = avc_request("gos2vin", {"plate": normalized})
    euro, resolved = await asyncio.gather(euro_task, resolve_task, return_exceptions=True)
    if isinstance(euro, HTTPException):
        euro_data = {"status": "unavailable", "error": euro.detail}
    elif isinstance(euro, Exception):
        euro_data = {"status": "unavailable", "error": "Проверка европротокола временно недоступна"}
    else:
        euro_data = {"status": "done" if euro.get("success") else "no_data_or_error", "data": euro}

    vin = None
    if isinstance(resolved, dict) and resolved.get("success"):
        vin = resolved.get("vin")
    archive_data: dict[str, Any]
    if vin:
        try:
            archive = await avc_request("accidents", {"vin": str(vin)}, timeout=100.0)
            archive_data = {"status": "done" if archive.get("success") else "no_data_or_error", "data": archive}
        except HTTPException as exc:
            archive_data = {"status": "unavailable", "error": exc.detail}
    elif isinstance(resolved, HTTPException):
        archive_data = {"status": "unavailable", "error": resolved.detail}
    else:
        archive_data = {"status": "skipped", "reason": "VIN не удалось определить по госномеру; архивный метод поставщика принимает VIN"}

    return {
        "provider": "AvtoVinCod",
        "plate": normalized,
        "vin_resolved_automatically": bool(vin),
        "vin": vin,
        "accidents_archive": archive_data,
        "europrotocol": euro_data,
        "realtime_gibdd": {"status": "not_requested", "note": "Отдельный метод /accidents-rt асинхронный и может выполняться до 40 минут; его нужно запускать отдельной фоновой задачей."},
        "notice": "Отчёт объединяет архивные записи и ДТП по европротоколу. Пустой результат не гарантирует отсутствие ДТП: покрытие источников ограничено. ДТП, оформленные без ГИБДД, могут отсутствовать в архиве ГИБДД; записи по европротоколу показаны отдельным блоком.",
    }



# --- Consent-based contact directory (no scraping or reverse phone lookup) ---
CONTACT_CONSENT_VERSION = "2027-01-01-v1"
_CONTACT_LOOKUP_WINDOWS: dict[str, list[float]] = {}


def _contacts_cipher():
    if not CONTACTS_ENCRYPTION_KEY:
        raise HTTPException(503, "Каталог контактов не настроен: задайте CONTACTS_ENCRYPTION_KEY")
    try:
        from cryptography.fernet import Fernet
        return Fernet(CONTACTS_ENCRYPTION_KEY.encode("ascii"))
    except Exception as exc:
        raise HTTPException(503, "Некорректный CONTACTS_ENCRYPTION_KEY; сгенерируйте ключ Fernet") from exc


def _contacts_hash_key() -> bytes:
    if not CONTACTS_HASH_KEY:
        raise HTTPException(503, "Каталог контактов не настроен: задайте CONTACTS_HASH_KEY")
    return CONTACTS_HASH_KEY.encode("utf-8")


def _db():
    path = CONTACTS_DB
    if path != ":memory:":
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""CREATE TABLE IF NOT EXISTS owner_contacts (
        plate_hash TEXT PRIMARY KEY, plate_enc TEXT NOT NULL, phone_enc TEXT NOT NULL,
        channel TEXT NOT NULL, channel_user TEXT NOT NULL, consent_at TEXT NOT NULL,
        consent_version TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
        association_status TEXT NOT NULL DEFAULT 'self_declared', updated_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS contact_pending (
        channel TEXT NOT NULL, channel_user TEXT NOT NULL, phone_enc TEXT NOT NULL,
        consent INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
        PRIMARY KEY(channel, channel_user)
    )""")
    conn.commit()
    return conn


@contextmanager
def _db_session():
    conn = _db()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _normalize_contact_plate(plate: str) -> str:
    normalized = re.sub(r"[\s-]+", "", plate.strip().upper()).replace("Ё", "Е")
    if not re.fullmatch(r"[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}", normalized):
        raise HTTPException(422, "Введите российский госномер в формате А000АА000")
    return normalized


def _plate_digest(plate: str) -> str:
    return hmac.new(_contacts_hash_key(), plate.encode("utf-8"), hashlib.sha256).hexdigest()


def _encrypt(value: str) -> str:
    return _contacts_cipher().encrypt(value.encode("utf-8")).decode("ascii")


def _decrypt(value: str) -> str:
    return _contacts_cipher().decrypt(value.encode("ascii")).decode("utf-8")


def _phone_normalize(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("8") and len(digits) == 11:
        digits = "7" + digits[1:]
    if len(digits) == 10:
        digits = "7" + digits
    if not re.fullmatch(r"[1-9]\d{9,14}", digits):
        raise HTTPException(422, "Не удалось распознать номер телефона")
    return "+" + digits


def _save_pending(channel: str, user_id: str, phone: str, consent: bool = False):
    with _db_session() as conn:
        conn.execute("""INSERT INTO contact_pending(channel,channel_user,phone_enc,consent,updated_at)
            VALUES(?,?,?,?,?) ON CONFLICT(channel,channel_user) DO UPDATE SET
            phone_enc=excluded.phone_enc, consent=excluded.consent, updated_at=excluded.updated_at""",
            (channel, user_id, _encrypt(_phone_normalize(phone)), int(consent), datetime.now(timezone.utc).isoformat()))


def _pending(channel: str, user_id: str):
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM contact_pending WHERE channel=? AND channel_user=?", (channel, user_id)).fetchone()
        return dict(row) if row else None


def _save_owner_contact(plate: str, phone: str, channel: str, user_id: str):
    normalized = _normalize_contact_plate(plate)
    phone = _phone_normalize(phone)
    digest = _plate_digest(normalized)
    now = datetime.now(timezone.utc).isoformat()
    with _db_session() as conn:
        existing = conn.execute("SELECT channel_user FROM owner_contacts WHERE plate_hash=? AND active=1", (digest,)).fetchone()
        if existing and existing["channel_user"] != user_id:
            raise HTTPException(409, "Для этого госномера уже есть активная добровольная привязка. Обратитесь в поддержку для проверки.")
        conn.execute("""INSERT INTO owner_contacts(plate_hash,plate_enc,phone_enc,channel,channel_user,consent_at,consent_version,active,association_status,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(plate_hash) DO UPDATE SET
            plate_enc=excluded.plate_enc, phone_enc=excluded.phone_enc, channel=excluded.channel,
            channel_user=excluded.channel_user, consent_at=excluded.consent_at,
            consent_version=excluded.consent_version, active=1,
            association_status='self_declared', updated_at=excluded.updated_at""",
            (digest, _encrypt(normalized), _encrypt(phone), channel, user_id, now, CONTACT_CONSENT_VERSION, 1, "self_declared", now))
        conn.execute("DELETE FROM contact_pending WHERE channel=? AND channel_user=?", (channel, user_id))


def _revoke_contacts(channel: str, user_id: str):
    with _db_session() as conn:
        cur = conn.execute("UPDATE owner_contacts SET active=0, phone_enc='', updated_at=? WHERE channel=? AND channel_user=?",
                           (datetime.now(timezone.utc).isoformat(), channel, user_id))
        conn.execute("DELETE FROM contact_pending WHERE channel=? AND channel_user=?", (channel, user_id))
        return cur.rowcount


def _contact_lookup_rate_limit(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    key = hashlib.sha256(client_ip.encode()).hexdigest()
    now = time.time()
    window = [t for t in _CONTACT_LOOKUP_WINDOWS.get(key, []) if now - t < 60]
    if len(window) >= 20:
        raise HTTPException(429, "Слишком много поисков контактов. Повторите через минуту.")
    window.append(now)
    _CONTACT_LOOKUP_WINDOWS[key] = window


async def _telegram_send(chat_id: int, text: str, reply_markup: Optional[dict] = None):
    if not TELEGRAM_BOT_TOKEN:
        return
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    async with httpx.AsyncClient(timeout=15) as client:
        await client.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage", json=payload)


@app.post("/api/v1/integrations/telegram/webhook")
async def telegram_webhook(request: Request):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_WEBHOOK_SECRET:
        raise HTTPException(503, "Telegram webhook не настроен")
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not hmac.compare_digest(supplied, TELEGRAM_WEBHOOK_SECRET):
        raise HTTPException(403, "Неверный секрет webhook")
    update = await request.json()
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    sender = message.get("from") or {}
    if chat.get("type") != "private" or not sender.get("id"):
        return {"ok": True}
    user_id = str(sender["id"])
    chat_id = int(chat["id"])
    text = (message.get("text") or "").strip()
    contact = message.get("contact")
    if contact:
        if str(contact.get("user_id", "")) != user_id or not contact.get("phone_number"):
            await _telegram_send(chat_id, "Для подтверждения отправьте именно свой контакт кнопкой ниже.")
            return {"ok": True}
        _save_pending("telegram", user_id, contact["phone_number"], False)
        await _telegram_send(chat_id,
            "Контакт получен и подтверждён Telegram. Чтобы разрешить показывать этот номер пользователям AutoProof при поиске указанного вами госномера, отправьте /consent yes. После согласия пришлите госномер. Вы сможете отозвать согласие командой /revoke.")
        return {"ok": True}
    if text.startswith("/start"):
        await _telegram_send(chat_id,
            "AutoProof Contacts. Я помогу добровольно подключить ваш контакт к автомобилю. Номер будет показываться пользователям, которые ищут привязанный вами госномер. Привязка госномера — само-заявленная, пока не проверена документально. Нажмите кнопку и поделитесь собственным контактом.",
            {"keyboard": [[{"text": "Поделиться моим номером", "request_contact": True}]], "resize_keyboard": True, "one_time_keyboard": True})
    elif text.lower() == "/consent yes":
        pending = _pending("telegram", user_id)
        if not pending:
            await _telegram_send(chat_id, "Сначала поделитесь своим контактом через кнопку /start.")
        else:
            _save_pending("telegram", user_id, _decrypt(pending["phone_enc"]), True)
            await _telegram_send(chat_id, "Согласие зафиксировано. Теперь отправьте госномер автомобиля, например А123ВС77. Вы подтверждаете, что имеете право разместить этот контакт для связи по этому автомобилю.")
    elif text == "/revoke":
        count = _revoke_contacts("telegram", user_id)
        await _telegram_send(chat_id, f"Согласие отозвано. Отключено привязок: {count}. Номер больше не выдаётся в поиске AutoProof.")
    elif text == "/status":
        with _db_session() as conn:
            count = conn.execute("SELECT COUNT(*) FROM owner_contacts WHERE channel='telegram' AND channel_user=? AND active=1", (user_id,)).fetchone()[0]
        await _telegram_send(chat_id, f"Активных привязок: {count}. Для отзыва используйте /revoke.")
    elif re.fullmatch(r"[АВЕКМНОРСТУХаекмнорстухЁё]\d{3}[АВЕКМНОРСТУХаекмнорстухЁё]{2}\d{2,3}", text):
        pending = _pending("telegram", user_id)
        if not pending or not pending["consent"]:
            await _telegram_send(chat_id, "Сначала подтвердите номер и согласие: /start, затем /consent yes.")
        else:
            _save_owner_contact(text, _decrypt(pending["phone_enc"]), "telegram", user_id)
            await _telegram_send(chat_id, f"Готово: контакт привязан к {text.upper()}. Номер виден только по точному поиску этого госномера. Отозвать согласие: /revoke.")
    else:
        await _telegram_send(chat_id, "Команды: /start — подключить контакт, /consent yes — дать согласие, затем отправить госномер; /status — статус; /revoke — удалить привязки.")
    return {"ok": True}


async def _whatsapp_send(to: str, body: str):
    if not WHATSAPP_ACCESS_TOKEN or not WHATSAPP_PHONE_NUMBER_ID:
        return
    url = f"https://graph.facebook.com/{WHATSAPP_GRAPH_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {"Authorization": f"Bearer {WHATSAPP_ACCESS_TOKEN}", "Content-Type": "application/json"}
    payload = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body}}
    async with httpx.AsyncClient(timeout=15) as client:
        await client.post(url, headers=headers, json=payload)


@app.get("/api/v1/integrations/whatsapp/webhook")
async def whatsapp_verify(request: Request):
    params = request.query_params
    if params.get("hub.mode") == "subscribe" and WHATSAPP_VERIFY_TOKEN and hmac.compare_digest(params.get("hub.verify_token", ""), WHATSAPP_VERIFY_TOKEN):
        return PlainTextResponse(params.get("hub.challenge", ""))
    raise HTTPException(403, "WhatsApp webhook verification failed")


@app.post("/api/v1/integrations/whatsapp/webhook")
async def whatsapp_webhook(request: Request):
    if not WHATSAPP_APP_SECRET:
        raise HTTPException(503, "WhatsApp webhook не настроен: отсутствует WHATSAPP_APP_SECRET")
    raw = await request.body()
    signature = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(WHATSAPP_APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(403, "Неверная подпись WhatsApp webhook")
    payload = json.loads(raw or b"{}")
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value") or {}
            meta = value.get("metadata") or {}
            if WHATSAPP_PHONE_NUMBER_ID and str(meta.get("phone_number_id", "")) != WHATSAPP_PHONE_NUMBER_ID:
                continue
            for msg in value.get("messages", []) or []:
                sender = str(msg.get("from", ""))
                if not sender or msg.get("type") != "text":
                    continue
                text = ((msg.get("text") or {}).get("body") or "").strip()
                if text.upper() in {"START", "СТАРТ", "ПОДКЛЮЧИТЬ"}:
                    _save_pending("whatsapp", sender, sender, False)
                    await _whatsapp_send(sender, "AutoProof Contacts: ваш номер WhatsApp получен из входящего сообщения. Чтобы разрешить показывать его при поиске вашего автомобиля, ответьте: ДА А123ВС77 (замените номер на свой). Вы подтверждаете право разместить контакт для связи по этому автомобилю. Привязка госномера само-заявленная. Для отзыва согласия отправьте STOP.")
                elif text.upper() == "STOP":
                    count = _revoke_contacts("whatsapp", sender)
                    await _whatsapp_send(sender, f"Согласие отозвано. Отключено привязок: {count}. Ваш номер больше не выдаётся в поиске AutoProof.")
                else:
                    match = re.fullmatch(r"(?:ДА|YES|CONSENT)\s+([АВЕКМНОРСТУХаекмнорстухЁё]\d{3}[АВЕКМНОРСТУХаекмнорстухЁё]{2}\d{2,3})", text, re.IGNORECASE)
                    if match:
                        # This inbound message itself contains an explicit consent command;
                        # WhatsApp supplies the sender number as the verified channel identity.
                        _save_pending("whatsapp", sender, sender, True)
                        _save_owner_contact(match.group(1), sender, "whatsapp", sender)
                        await _whatsapp_send(sender, f"Готово: контакт привязан к {match.group(1).upper()}. Номер доступен по точному поиску госномера. Отозвать согласие: STOP.")
                    elif text.upper() not in {"START", "СТАРТ", "ПОДКЛЮЧИТЬ", "STOP"}:
                        await _whatsapp_send(sender, "Отправьте START для подключения, затем ДА А123ВС77 для согласия и привязки. Для удаления — STOP.")
    return {"ok": True}


@app.get("/api/v1/contacts/{plate}")
async def lookup_owner_contact(plate: str, request: Request):
    """Return only contacts explicitly shared by their owner for this exact plate."""
    _contact_lookup_rate_limit(request)
    normalized = _normalize_contact_plate(plate)
    digest = _plate_digest(normalized)
    with _db_session() as conn:
        row = conn.execute("SELECT * FROM owner_contacts WHERE plate_hash=? AND active=1", (digest,)).fetchone()
    if not row:
        return {
            "plate": normalized, "found": False,
            "telegram_bot_url": f"https://t.me/{TELEGRAM_BOT_USERNAME}" if TELEGRAM_BOT_USERNAME else None,
            "whatsapp_registration_available": bool(WHATSAPP_PUBLIC_NUMBER),
            "whatsapp_link": ("https://wa.me/" + re.sub(r"\D", "", WHATSAPP_PUBLIC_NUMBER) + "?text=START") if WHATSAPP_PUBLIC_NUMBER else None,
            "message": "Публичный или добровольно подключённый контакт не найден. Владелец может самостоятельно подключить номер через Telegram или WhatsApp."
        }
    phone = _decrypt(row["phone_enc"])
    return {
        "plate": normalized, "found": True, "phone": phone,
        "channel": row["channel"], "consent_at": row["consent_at"],
        "consent_version": row["consent_version"],
        "association_status": row["association_status"],
        "notice": "Номер предоставлен владельцем добровольно. Привязка госномера само-заявленная и не является независимым подтверждением права собственности."
    }


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "AutoProof API",
        "version": APP_VERSION,
        "provider": "AvtoVinCod + Avtocod",
        "avtovincod_configured": bool(AVC_TOKEN),
        "contacts_store_configured": bool(CONTACTS_ENCRYPTION_KEY and CONTACTS_HASH_KEY),
        "telegram_bot_configured": bool(TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET),
        "whatsapp_webhook_configured": bool(WHATSAPP_APP_SECRET and WHATSAPP_VERIFY_TOKEN and WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID),
        "provider_configured": provider_configured(),
        "live_checks_available": provider_configured(),
        "message": "AvtoVinCod token is configured." if AVC_TOKEN else "Set avtovincod_token in server/config.json. Avtocod B2B credentials are separate.",
    }


@app.get("/api/v1/provider/report-types")
async def report_types():
    """Return report types available to this contracted provider account."""
    payload = await provider_request("GET", "/user/report_types", params={"_can_generate": "true", "_content": "true"})
    return {"provider": "Avtocod", "data": payload.get("data", [])}


@app.get("/api/v1/provider/balance")
async def provider_balance():
    if not REPORT_TYPE:
        raise HTTPException(503, "Не задан AUTOCODE_REPORT_TYPE_UID")
    payload = await provider_request("GET", f"/user/balance/{REPORT_TYPE}")
    return {"provider": "Avtocod", "data": payload.get("data", [])}


@app.post("/api/v1/check")
async def check_vehicle(req: CheckRequest):
    if not REPORT_TYPE:
        raise HTTPException(503, "Реальные отчёты пока недоступны: сначала подключите коммерческий API Автокода")

    query_type, query = validate_identifier(req)
    # The provider supports idempotence keys to prevent duplicate charge on retries.
    idempotence_key = str(uuid.uuid4())
    created = await provider_request(
        "POST",
        f"/user/reports/{REPORT_TYPE}/_make",
        json={"queryType": query_type, "query": query, "idempotenceKey": idempotence_key},
    )
    records = created.get("data") or []
    if not records or not isinstance(records[0], dict) or not records[0].get("uid"):
        raise HTTPException(502, "Поставщик не вернул идентификатор отчёта")
    report_uid = str(records[0]["uid"])

    latest: dict[str, Any] = {}
    complete = False
    for attempt in range(POLL_ATTEMPTS):
        payload = await provider_request(
            "GET", f"/user/reports/{report_uid}", params={"_content": "true"}
        )
        rows = payload.get("data") or []
        if rows and isinstance(rows[0], dict):
            latest = rows[0]
            # Missing progress_wait must never be treated as a successful completion.
            if "progress_wait" in latest:
                try:
                    complete = int(latest["progress_wait"]) == 0
                except (TypeError, ValueError):
                    complete = False
            if complete:
                break
        if attempt < POLL_ATTEMPTS - 1:
            await asyncio.sleep(POLL_INTERVAL)

    source_rows = ((latest.get("state") or {}).get("sources") or [])
    sources = []
    for item in source_rows:
        if isinstance(item, dict):
            sources.append({
                "id": item.get("_id") or item.get("id") or "unknown",
                "state": item.get("state", "UNKNOWN"),
                "extended_state": item.get("extended_state"),
            })

    return {
        "provider": "Avtocod",
        "provider_report_id": report_uid,
        "query_type": query_type,
        "query": query,
        "complete": complete,
        "progress_ok": latest.get("progress_ok"),
        "progress_wait": latest.get("progress_wait"),
        "progress_error": latest.get("progress_error"),
        "sources": sources,
        "report": latest.get("report") or latest.get("content") or {},
        "checked_at": latest.get("updated_at") or latest.get("stamp"),
        "notice": (
            "Информация предоставлена коммерческим поставщиком. Отсутствие записи не доказывает отсутствие события. "
            "Сверьте документы и осмотрите автомобиль очно."
        ),
    }
