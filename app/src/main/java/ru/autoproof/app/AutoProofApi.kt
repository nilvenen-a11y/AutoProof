package ru.autoproof.app

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.json.JSONArray
import java.net.HttpURLConnection
import java.net.URL

data class PublicOffer(val title: String, val details: String, val url: String)

/** Change to your deployed HTTPS backend before release. Emulator localhost alias: 10.0.2.2 */
private val AUTO_PROOF_API_BASE = BuildConfig.AUTO_PROOF_API_BASE.trimEnd('/')

object AutoProofApi {
    suspend fun freeCheck(vin: String): String = withContext(Dispatchers.IO) {
        val encodedVin = java.net.URLEncoder.encode(vin.trim().uppercase(), "UTF-8")
        val base = AUTO_PROOF_API_BASE
        require(base.startsWith("https://") || BuildConfig.DEBUG) {
            "Для релизной версии укажите HTTPS-адрес сервера AutoProof."
        }
        val connection = (URL("$base/api/v1/free-check?vin=$encodedVin").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 12000
            readTimeout = 25000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val response = stream.bufferedReader().use { it.readText() }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(response).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Ошибка сервера: HTTP $code")
            }
            val json = JSONObject(response)
            val decoder = json.optJSONObject("decoder")
            val data = decoder?.optJSONObject("data")
            buildString {
                append("БЕСПЛАТНАЯ ПРЕДВАРИТЕЛЬНАЯ ПРОВЕРКА\n")
                append("VIN: ${json.optString("vin")}\n\n")
                append("Декодирование VIN (NHTSA): ")
                append(when (decoder?.optString("status")) {
                    "decoded" -> "найдены отдельные характеристики\n"
                    "no_data" -> "характеристики не найдены\n"
                    else -> "сервис недоступен\n"
                })
                if (data != null) {
                    val keys = data.keys()
                    while (keys.hasNext()) {
                        val key = keys.next()
                        append("• $key: ${data.optString(key)}\n")
                    }
                }
                append("\n${decoder?.optString("note")}\n\n")
                append("ОФИЦИАЛЬНЫЕ ПРОВЕРКИ\n")
                val sources = json.optJSONArray("sources")
                if (sources != null) for (i in 0 until sources.length()) {
                    val item = sources.optJSONObject(i) ?: continue
                    append("• ${item.optString("name")}: ${item.optString("url")}\n")
                    append("  ${item.optString("note")}\n")
                }
                append("\n${json.optString("notice")}")
            }
        } finally { connection.disconnect() }
    }

    suspend fun freePlateCheck(plate: String): String = withContext(Dispatchers.IO) {
        val encodedPlate = java.net.URLEncoder.encode(plate.trim().uppercase(), "UTF-8")
        val base = AUTO_PROOF_API_BASE
        require(base.startsWith("https://") || BuildConfig.DEBUG) {
            "Для релизной версии укажите HTTPS-адрес сервера AutoProof."
        }
        val connection = (URL("$base/api/v1/free-check-plate?plate=$encodedPlate").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 12000
            readTimeout = 20000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val response = stream.bufferedReader().use { it.readText() }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(response).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Ошибка сервера: HTTP $code")
            }
            val json = JSONObject(response)
            buildString {
                append("ПРОВЕРКА ТОЛЬКО ПО ГОСНОМЕРУ\n")
                append("Госномер: ${json.optString("plate")}\n")
                append("VIN не запрашивался и не использовался.\n\n")
                val sources = json.optJSONArray("sources")
                if (sources != null) for (i in 0 until sources.length()) {
                    val item = sources.optJSONObject(i) ?: continue
                    append("${i + 1}. ${item.optString("name")}\n")
                    append("Что можно проверить: ${item.optString("what")}\n")
                    append("Что потребуется: ${item.optString("requirements")}\n")
                    append("Ссылка: ${item.optString("url")}\n")
                    append("Важно: ${item.optString("note")}\n\n")
                }
                append(json.optString("notice"))
            }
        } finally { connection.disconnect() }
    }

    suspend fun lookupOwnerContact(plate: String): String = withContext(Dispatchers.IO) {
        val encoded = java.net.URLEncoder.encode(plate.trim().uppercase(), "UTF-8")
        val base = AUTO_PROOF_API_BASE
        require(base.startsWith("https://") || BuildConfig.DEBUG) { "Для релизной версии укажите HTTPS-адрес сервера AutoProof." }
        val connection = (URL("$base/api/v1/contacts/$encoded").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 10000
            readTimeout = 12000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val response = stream.bufferedReader().use { it.readText() }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(response).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Ошибка сервера: HTTP $code")
            }
            val json = JSONObject(response)
            buildString {
                append("\n\nКОНТАКТ ВЛАДЕЛЬЦА (ДОБРОВОЛЬНОЕ СОГЛАСИЕ)\n")
                if (json.optBoolean("found")) {
                    append("Телефон: ${json.optString("phone")}\n")
                    append("Канал подтверждения: ${json.optString("channel")}\n")
                    append("Согласие от: ${json.optString("consent_at")}\n")
                    append("Статус привязки автомобиля: ${json.optString("association_status")}\n")
                    append(json.optString("notice"))
                } else {
                    append("Контакт не найден.\n")
                    val bot = json.optString("telegram_bot_url").takeIf { it.isNotBlank() && it != "null" }
                    val wa = json.optString("whatsapp_link").takeIf { it.isNotBlank() && it != "null" }
                    if (bot != null) append("Подключить контакт через Telegram: $bot\n")
                    if (wa != null) append("Подключить контакт через WhatsApp: $wa\n")
                    append(json.optString("message"))
                }
            }
        } finally { connection.disconnect() }
    }

    suspend fun plateData(plate: String): String = withContext(Dispatchers.IO) {
        val encoded = java.net.URLEncoder.encode(plate.trim().uppercase(), "UTF-8")
        require(AUTO_PROOF_API_BASE.startsWith("https://") || BuildConfig.DEBUG) { "Для релизной версии укажите HTTPS-адрес сервера AutoProof." }
        val connection = (URL("$AUTO_PROOF_API_BASE/api/v1/plate-data?plate=$encoded").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"; connectTimeout = 15000; readTimeout = 150000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val code = connection.responseCode
            val response = (if (code in 200..299) connection.inputStream else connection.errorStream).bufferedReader().use { it.readText() }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(response).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Ошибка сервера: HTTP $code")
            }
            val root = JSONObject(response)
            val checks = root.optJSONObject("checks") ?: JSONObject()
            val labels = mapOf("brief" to "Характеристики", "osago" to "ОСАГО", "probeg" to "Пробег и техосмотр", "taxi" to "Такси", "sharing" to "Каршеринг", "nomerogram" to "Фотографии")
            buildString {
                append("АВТОМАТИЧЕСКИЕ ПРОВЕРКИ AVTOVINCOD ПО ГОСНОМЕРУ\n")
                append("Госномер: ${root.optString("plate")}\n")
                for ((key, label) in labels) {
                    val section = checks.optJSONObject(key) ?: continue
                    val status = section.optString("status", "unavailable")
                    append("\n$label: ")
                    append(when (status) { "found" -> "найдены данные"; "completed_no_results" -> "запрос выполнен, совпадений нет"; else -> "недоступно" })
                    val data = section.optJSONObject("data")
                    if (data != null) {
                        if (data.has("found")) append("; записей: ${data.optInt("found")}")
                        val billing = data.optJSONObject("billing")
                        if (billing != null && billing.has("charged")) append("; списано: ${billing.opt("charged")} ₽")
                    }
                    if (section.has("error")) append(" (${section.optString("error")})")
                }
                val billing = root.optJSONObject("billing")
                if (billing != null) append("\n\nСуммарное списание по ответам: ${billing.opt("charged_total")} ₽")
                append("\n\n${root.optString("notice")}")
            }
        } finally { connection.disconnect() }
    }

    suspend fun plateAccidents(plate: String): String = withContext(Dispatchers.IO) {
        val encoded = java.net.URLEncoder.encode(plate.trim().uppercase(), "UTF-8")
        val base = AUTO_PROOF_API_BASE
        require(base.startsWith("https://") || BuildConfig.DEBUG) { "Для релизной версии укажите HTTPS-адрес сервера AutoProof." }
        val connection = (URL("$base/api/v1/plate-accidents?plate=$encoded").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 15000
            readTimeout = 120000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val response = stream.bufferedReader().use { it.readText() }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(response).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Ошибка сервера: HTTP $code")
            }
            val json = JSONObject(response)
            val archive = json.optJSONObject("accidents_archive")
            val archiveData = archive?.optJSONObject("data")
            val euro = json.optJSONObject("europrotocol")
            val euroData = euro?.optJSONObject("data")
            buildString {
                append("ИСТОРИЯ ДТП ПО ГОСНОМЕРУ\n")
                append("Госномер: ${json.optString("plate")}\n")
                append("VIN определён автоматически: ${if (json.optBoolean("vin_resolved_automatically")) "да" else "нет"}\n")
                if (json.optString("vin").isNotBlank() && json.optString("vin") != "null") append("VIN: ${json.optString("vin")}\n")
                append("\nАРХИВ ДТП\n")
                if (archiveData != null) {
                    append("Найдено: ${archiveData.optInt("found", 0)}\n")
                    append("Дата проверки: ${archiveData.optString("checkedAt", "не указана")}\n")
                    val records = archiveData.optJSONArray("records")
                    if (records != null) for (i in 0 until records.length()) {
                        val item = records.optJSONObject(i) ?: continue
                        append("• ${item.optString("date", "дата неизвестна")} — ${item.optString("type", "ДТП")}; ${item.optString("region", item.optString("place", "место не указано"))}; повреждения: ${item.optString("damageState", item.optString("damage", "не указаны"))}; источник: ${item.optString("source", "не указан")}\n")
                    }
                } else append("Статус: ${archive?.optString("status", "нет данных")}; ${archive?.optString("reason", archive?.optString("error", "подробности недоступны"))}\n")
                append("\nДТП ПО ЕВРОПРОТОКОЛУ\n")
                if (euroData != null) {
                    append("Найдено: ${euroData.optInt("found", 0)}\n")
                    val items = euroData.optJSONArray("items")
                    if (items != null) for (i in 0 until items.length()) {
                        val item = items.optJSONObject(i) ?: continue
                        append("• ${item.optString("date", "дата неизвестна")} — ${item.optString("insurer", "страховая не указана")}; полис: ${item.optString("policy", "не указан")}; случай: ${item.optString("caseId", "не указан")}\n")
                    }
                } else append("Статус: ${euro?.optString("status", "нет данных")}; ${euro?.optString("error", "подробности недоступны")}\n")
                append("\n${json.optString("notice")}")
            }
        } finally { connection.disconnect() }
    }

    suspend fun plateOffers(plate: String): List<PublicOffer> = withContext(Dispatchers.IO) {
        val encoded = java.net.URLEncoder.encode(plate.trim().uppercase(), "UTF-8")
        require(AUTO_PROOF_API_BASE.startsWith("https://") || BuildConfig.DEBUG) { "Для релизной версии укажите HTTPS-адрес сервера AutoProof." }
        val connection = (URL("$AUTO_PROOF_API_BASE/api/v1/plate-offers?plate=$encoded").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"; connectTimeout = 15000; readTimeout = 80000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val code = connection.responseCode
            val response = (if (code in 200..299) connection.inputStream else connection.errorStream).bufferedReader().use { it.readText() }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(response).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Ошибка сервера: HTTP $code")
            }
            val root = JSONObject(response)
            val data = root.optJSONObject("data") ?: JSONObject()
            val found = mutableListOf<PublicOffer>()
            fun walk(value: Any?, depth: Int) {
                if (depth > 6 || found.size >= 30) return
                when (value) {
                    is JSONObject -> {
                        val url = sequenceOf("url", "link", "href", "adUrl", "offerUrl", "sourceUrl")
                            .map { value.optString(it) }.firstOrNull { it.startsWith("https://", true) }
                        if (url != null) {
                            val title = sequenceOf("title", "name", "model", "caption").map { value.optString(it) }
                                .firstOrNull { it.isNotBlank() && it != "null" } ?: "Объявление о продаже"
                            val details = listOf(
                                "date" to "Дата", "price" to "Цена", "mileage" to "Пробег", "city" to "Город"
                            ).mapNotNull { (key, label) -> value.optString(key).takeIf { it.isNotBlank() && it != "null" }?.let { "$label: $it" } }
                                .joinToString(" · ")
                            if (found.none { it.url == url }) found.add(PublicOffer(title, details, url))
                        }
                        val keys = value.keys(); while (keys.hasNext()) walk(value.opt(keys.next()), depth + 1)
                    }
                    is JSONArray -> for (i in 0 until value.length()) walk(value.opt(i), depth + 1)
                }
            }
            walk(data, 0)
            found
        } finally { connection.disconnect() }
    }

    suspend fun check(vin: String, plate: String): String = withContext(Dispatchers.IO) {
        require(AUTO_PROOF_API_BASE.startsWith("https://") || BuildConfig.DEBUG) {
            "Для релизной версии укажите HTTPS-адрес сервера AutoProof в AUTOPROOF_API_BASE_URL."
        }
        val body = JSONObject().apply {
            if (vin.isNotBlank()) put("vin", vin.trim().uppercase())
            if (plate.isNotBlank()) put("plate", plate.trim().uppercase())
        }.toString()
        val connection = (URL("$AUTO_PROOF_API_BASE/api/v1/check").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 15000
            readTimeout = 110000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("Accept", "application/json")
        }
        try {
            connection.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val response = stream.bufferedReader().use { it.readText() }
            if (code !in 200..299) {
                val detail = runCatching { JSONObject(response).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "Ошибка сервера: HTTP $code")
            }
            val json = JSONObject(response)
            val complete = json.optBoolean("complete", false)
            val ok = json.optInt("progress_ok", 0)
            val waiting = json.optInt("progress_wait", 0)
            val errors = json.optInt("progress_error", 0)
            val sources = json.optJSONArray("sources")?.length() ?: 0
            val checkedAt = json.optString("checked_at").takeIf { it.isNotBlank() && it != "null" }
            buildString {
                append("Поставщик: ${json.optString("provider")}.\n")
                append("Ответивших источников: $ok; ожидают: $waiting; ошибки: $errors.\n")
                append("Источников в отчёте: $sources.\n")
                append(if (complete) "Формирование отчёта завершено." else "Отчёт пока частичный: не все источники ответили.")
                if (checkedAt != null) append("\nДата обновления: $checkedAt")
                append("\n\n${json.optString("notice")}")
            }
        } finally {
            connection.disconnect()
        }
    }
}
