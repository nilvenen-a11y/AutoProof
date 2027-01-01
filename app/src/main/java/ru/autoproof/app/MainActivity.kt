package ru.autoproof.app

import android.os.Bundle
import android.content.Intent
import android.net.Uri
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch

private val Navy = Color(0xFF0B1422)
private val Panel = Color(0xFF142236)
private val Panel2 = Color(0xFF1A2B42)
private val Mint = Color(0xFF62D6C0)
private val Muted = Color(0xFF91A2B8)
private val White = Color(0xFFF4F7FB)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { AutoProofApp() }
    }
}

private enum class Screen { HOME, CHECK, INSPECTION, GARAGE, REPORT }

@Composable
private fun AutoProofApp() {
    var screen by remember { mutableStateOf(Screen.HOME) }
    var vin by remember { mutableStateOf("") }
    var plate by remember { mutableStateOf("") }
    var vehicle by remember { mutableStateOf("Toyota Camry · 2018") }
    var started by remember { mutableStateOf(false) }
    var checkedItems by remember { mutableStateOf(setOf<String>()) }
    var notes by remember { mutableStateOf("") }
    var providerStatus by remember { mutableStateOf("Реальные данные ещё не запрашивались") }
    var publicOffers by remember { mutableStateOf(emptyList<PublicOffer>()) }
    var offersStatus by remember { mutableStateOf("Объявления ещё не искались") }
    val scope = rememberCoroutineScope()

    MaterialTheme(colorScheme = darkColorScheme(
        background = Navy, surface = Panel, primary = Mint,
        onPrimary = Navy, onBackground = White, onSurface = White,
        secondary = Muted
    )) {
        Scaffold(
            containerColor = Navy,
            bottomBar = {
                NavigationBar(containerColor = Panel, contentColor = Muted) {
                    NavItem("Главная", Icons.Default.Home, screen == Screen.HOME) { screen = Screen.HOME }
                    NavItem("Проверка", Icons.Default.Search, screen == Screen.CHECK) { screen = Screen.CHECK }
                    NavItem("Осмотр", Icons.Default.FactCheck, screen == Screen.INSPECTION) { screen = Screen.INSPECTION }
                    NavItem("Авто", Icons.Default.DirectionsCar, screen == Screen.GARAGE) { screen = Screen.GARAGE }
                }
            }
        ) { padding ->
            Box(Modifier.fillMaxSize().padding(padding)) {
                when (screen) {
                    Screen.HOME -> HomeScreen(
                        vehicle = if (started) vehicle else null,
                        onCheck = { screen = Screen.CHECK },
                        onInspect = { screen = Screen.INSPECTION },
                        onReport = { screen = Screen.REPORT }
                    )
                    Screen.CHECK -> CheckScreen(
                        vin, { vin = it; if (it.isNotBlank()) plate = "" },
                        plate, { plate = it; if (it.isNotBlank()) vin = "" },
                        onStart = {
                            if (vin.length == 17) {
                                vehicle = "Автомобиль · ${vin.takeLast(6)}"
                                started = true
                                providerStatus = "Запрашиваем бесплатное декодирование VIN…"
                                screen = Screen.REPORT
                                scope.launch {
                                    providerStatus = try { AutoProofApi.freeCheck(vin) }
                                    catch (e: Exception) { "Проверка VIN не выполнена: ${e.message ?: "нет соединения"}." }
                                }
                            }
                        },
                        onPlateStart = {
                            if (plate.isNotBlank()) {
                                vehicle = "Автомобиль · ${plate.uppercase()}"
                                started = true
                                providerStatus = "Подготавливаем проверку только по госномеру…"
                                screen = Screen.REPORT
                                scope.launch {
                                    val basic = try { AutoProofApi.freePlateCheck(plate) }
                                    catch (e: Exception) { "Базовая проверка по госномеру: ${e.message ?: "нет соединения"}." }
                                    val avcData = try { AutoProofApi.plateData(plate) }
                                    catch (e: Exception) { "Автоматические проверки AvtoVinCod не выполнены: ${e.message ?: "нет соединения"}. Проверьте server/config.json на сервере." }
                                    val accidents = try { AutoProofApi.plateAccidents(plate) }
                                    catch (e: Exception) { "История ДТП пока недоступна: ${e.message ?: "нет соединения"}. Проверьте avc_token в server/config.json на сервере." }
                                    val contact = try { AutoProofApi.lookupOwnerContact(plate) }
                                    catch (e: Exception) { "\n\nКонтакт владельца пока недоступен: ${e.message ?: "нет соединения"}." }
                                    val offers = try { AutoProofApi.plateOffers(plate) }
                                    catch (e: Exception) {
                                        offersStatus = "Поиск объявлений не выполнен: ${e.message ?: "нет соединения"}"
                                        emptyList()
                                    }
                                    publicOffers = offers
                                    offersStatus = if (offers.isEmpty()) "Поставщик не вернул публичных объявлений со ссылками." else "Найдено публичных объявлений: ${offers.size}"
                                    providerStatus = basic + "\n\n" + avcData + "\n\n" + accidents + contact
                                }
                            }
                        }
                    )
                    Screen.INSPECTION -> InspectionScreen(checkedItems, { checkedItems = it }, notes, { notes = it })
                    Screen.GARAGE -> GarageScreen(started, vehicle) { screen = Screen.REPORT }
                    Screen.REPORT -> ReportScreen(started, vehicle, vin, plate, checkedItems.size, providerStatus, publicOffers, offersStatus, onInspect = { screen = Screen.INSPECTION }, onCheck = { screen = Screen.CHECK })
                }
            }
        }
    }
}

@Composable
private fun NavItem(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector, selected: Boolean, onClick: () -> Unit) {
    NavigationBarItem(selected = selected, onClick = onClick, icon = { Icon(icon, null) }, label = { Text(label, fontSize = 11.sp) }, colors = NavigationBarItemDefaults.colors(selectedIconColor = Mint, selectedTextColor = Mint, indicatorColor = Panel2, unselectedIconColor = Muted, unselectedTextColor = Muted))
}

@Composable
private fun HomeScreen(vehicle: String?, onCheck: () -> Unit, onInspect: () -> Unit, onReport: () -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(18.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(42.dp).background(Panel2, RoundedCornerShape(14.dp)), contentAlignment = Alignment.Center) { Icon(Icons.Default.VerifiedUser, null, tint = Mint) }
            Spacer(Modifier.width(10.dp))
            Column { Text("AutoProof", fontSize = 22.sp, fontWeight = FontWeight.Bold); Text("Проверяй до покупки", color = Muted, fontSize = 12.sp) }
            Spacer(Modifier.weight(1f)); Icon(Icons.Default.NotificationsNone, null, tint = Muted)
        }
        Box(Modifier.fillMaxWidth().background(Panel, RoundedCornerShape(26.dp)).padding(20.dp)) {
            Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                Text("Покупка без\nнеприятных сюрпризов", fontSize = 27.sp, lineHeight = 32.sp, fontWeight = FontWeight.Bold)
                Text("Проверь историю, оцени состояние и собери факты об автомобиле в одном отчёте.", color = Muted, fontSize = 14.sp)
                Button(onClick = onCheck, modifier = Modifier.fillMaxWidth().height(52.dp), shape = RoundedCornerShape(16.dp)) { Icon(Icons.Default.Search, null); Spacer(Modifier.width(8.dp)); Text("Проверить автомобиль", fontWeight = FontWeight.Bold) }
                Row(verticalAlignment = Alignment.CenterVertically) { Icon(Icons.Default.Lock, null, tint = Mint, modifier = Modifier.size(15.dp)); Spacer(Modifier.width(6.dp)); Text("Прозрачные результаты и источники", color = Muted, fontSize = 11.sp) }
            }
        }
        Text("Инструменты покупателя", fontSize = 18.sp, fontWeight = FontWeight.Bold)
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            FeatureCard("Осмотр", "Проверь  кузов и узлы", Icons.Default.FactCheck, Modifier.weight(1f), onInspect)
            FeatureCard("Отчёт", "Собери результаты", Icons.Default.Description, Modifier.weight(1f), onReport)
        }
        Text("Последняя проверка", fontSize = 18.sp, fontWeight = FontWeight.Bold)
        if (vehicle != null) {
            Surface(color = Panel, shape = RoundedCornerShape(18.dp), modifier = Modifier.fillMaxWidth().clickable { onReport() }) {
                Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) { Icon(Icons.Default.DirectionsCar, null, tint = Mint, modifier = Modifier.size(30.dp)); Spacer(Modifier.width(12.dp)); Column(Modifier.weight(1f)) { Text(vehicle, fontWeight = FontWeight.SemiBold); Text("Черновик проверки · демо", color = Muted, fontSize = 12.sp) }; Icon(Icons.Default.ChevronRight, null, tint = Muted) }
            }
        } else {
            Text("Здесь появятся автомобили, которые вы проверяли.", color = Muted, fontSize = 13.sp)
        }
        Text("Бесплатный режим: декодирование VIN и переходы к официальным источникам. Полная история автомобиля автоматически не загружается.", color = Muted, fontSize = 11.sp)
    }
}

@Composable
private fun FeatureCard(title: String, subtitle: String, icon: androidx.compose.ui.graphics.vector.ImageVector, modifier: Modifier, onClick: () -> Unit) {
    Surface(color = Panel, shape = RoundedCornerShape(18.dp), modifier = modifier.clickable { onClick() }) {
        Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) { Icon(icon, null, tint = Mint); Text(title, fontWeight = FontWeight.Bold); Text(subtitle, color = Muted, fontSize = 11.sp) }
    }
}

@Composable
private fun CheckScreen(vin: String, onVin: (String) -> Unit, plate: String, onPlate: (String) -> Unit, onStart: () -> Unit, onPlateStart: () -> Unit) {
    val validVin = vin.length == 17 && vin.all { it.isLetterOrDigit() && it.uppercaseChar() !in listOf('I', 'O', 'Q') }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Text("Новая проверка", fontSize = 26.sp, fontWeight = FontWeight.Bold)
        Text("Укажите идентификатор автомобиля. Для полноценной проверки понадобится доступ к соответствующим источникам данных.", color = Muted, fontSize = 13.sp)
        Text("VIN-номер", fontWeight = FontWeight.SemiBold)
        OutlinedTextField(value = vin, onValueChange = { onVin(it.uppercase().filter { c -> c.isLetterOrDigit() }.take(17)) }, modifier = Modifier.fillMaxWidth(), placeholder = { Text("17 символов", color = Muted) }, singleLine = true, keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Characters), shape = RoundedCornerShape(14.dp), colors = fieldColors())
        Text(if (vin.isEmpty()) "VIN обычно указан в СТС и на кузове автомобиля." else if (validVin) "Формат VIN выглядит корректно." else "Введите 17 допустимых символов VIN.", color = if (validVin) Mint else Muted, fontSize = 11.sp)
        Row(verticalAlignment = Alignment.CenterVertically) { HorizontalDivider(Modifier.weight(1f), color = Panel2); Text(" ИЛИ ", color = Muted, fontSize = 11.sp); HorizontalDivider(Modifier.weight(1f), color = Panel2) }
        Text("Государственный номер", fontWeight = FontWeight.SemiBold)
        OutlinedTextField(value = plate, onValueChange = { onPlate(it.uppercase().take(12)) }, modifier = Modifier.fillMaxWidth(), placeholder = { Text("А000АА 000", color = Muted) }, singleLine = true, keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Characters), shape = RoundedCornerShape(14.dp), colors = fieldColors())
        Button(onClick = onStart, enabled = validVin, modifier = Modifier.fillMaxWidth().height(52.dp), shape = RoundedCornerShape(15.dp)) { Text("Проверить по VIN") }
        Text("Отдельная проверка только по госномеру", fontWeight = FontWeight.SemiBold)
        Text("VIN не нужен. Для официального запроса через Госуслуги понадобится СТС и подтверждённая учётная запись.", color = Muted, fontSize = 12.sp)
        OutlinedButton(onClick = onPlateStart, enabled = plate.matches(Regex("[АВЕКМНОРСТУХ]\\d{3}[АВЕКМНОРСТУХ]{2}\\d{2,3}")), modifier = Modifier.fillMaxWidth().height(52.dp), shape = RoundedCornerShape(15.dp)) { Text("Проверить только по госномеру — без VIN") }
        Surface(color = Panel, shape = RoundedCornerShape(16.dp)) { Row(Modifier.padding(14.dp), verticalAlignment = Alignment.Top) { Icon(Icons.Default.Info, null, tint = Mint); Spacer(Modifier.width(10.dp)); Text("AutoProof покажет доступные бесплатные источники и откроет их сайты. Результаты внешних сайтов не подменяются и не выдаются за автоматически полученные данные.", color = Muted, fontSize = 12.sp) } }
    }
}

private fun fieldColors() = OutlinedTextFieldDefaults.colors(focusedBorderColor = Mint, unfocusedBorderColor = Panel2, focusedTextColor = White, unfocusedTextColor = White, cursorColor = Mint)

private val inspectionGroups = mapOf(
    "Кузов и внешнее состояние" to listOf("Зазоры между кузовными панелями", "Следы окраски или ремонта", "Коррозия и сколы", "Стёкла и светотехника", "Шины и диски"),
    "Двигатель и трансмиссия" to listOf("Посторонние шумы двигателя", "Подтёки технических жидкостей", "Работа коробки передач", "Состояние выхлопа"),
    "Салон и электроника" to listOf("Работа климатической системы", "Проверка электрооборудования", "Состояние салона", "Работа подушек безопасности по диагностике"),
    "Документы" to listOf("Сверены VIN и документы", "Проверен продавец и полномочия", "Сервисная история подтверждена документами")
)

@Composable
private fun InspectionScreen(checked: Set<String>, onChecked: (Set<String>) -> Unit, notes: String, onNotes: (String) -> Unit) {
    val all = inspectionGroups.values.flatten()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Осмотр автомобиля", fontSize = 26.sp, fontWeight = FontWeight.Bold)
        Text("Отметьте пункты, которые лично проверили. Не отмечайте то, что не удалось проверить.", color = Muted, fontSize = 13.sp)
        Row(verticalAlignment = Alignment.CenterVertically) { Text("Выполнено", color = Muted); Spacer(Modifier.weight(1f)); Text("${checked.size} / ${all.size}", color = Mint, fontWeight = FontWeight.Bold) }
        LinearProgressIndicator(progress = { checked.size.toFloat() / all.size }, modifier = Modifier.fillMaxWidth().height(7.dp), color = Mint, trackColor = Panel2)
        inspectionGroups.forEach { (group, items) ->
            Text(group, fontWeight = FontWeight.Bold, fontSize = 16.sp)
            Surface(color = Panel, shape = RoundedCornerShape(16.dp)) {
                Column(Modifier.padding(horizontal = 12.dp)) {
                    items.forEachIndexed { index, item ->
                        Row(Modifier.fillMaxWidth().clickable { onChecked(if (item in checked) checked - item else checked + item) }.padding(vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
                            Checkbox(checked = item in checked, onCheckedChange = { onChecked(if (it) checked + item else checked - item) }, colors = CheckboxDefaults.colors(checkedColor = Mint, checkmarkColor = Navy))
                            Text(item, fontSize = 13.sp, color = White)
                        }
                        if (index != items.lastIndex) HorizontalDivider(color = Panel2)
                    }
                }
            }
        }
        Text("Заметки и обнаруженные дефекты", fontWeight = FontWeight.SemiBold)
        OutlinedTextField(value = notes, onValueChange = onNotes, modifier = Modifier.fillMaxWidth(), minLines = 3, placeholder = { Text("Например: царапина на правой двери...", color = Muted) }, shape = RoundedCornerShape(14.dp), colors = fieldColors())
        Text("Чек-лист не заменяет диагностику в автосервисе.", color = Muted, fontSize = 11.sp)
    }
}

@Composable
private fun GarageScreen(hasCar: Boolean, vehicle: String, onOpen: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(20.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Text("Мои автомобили", fontSize = 26.sp, fontWeight = FontWeight.Bold)
        if (hasCar) Surface(color = Panel, shape = RoundedCornerShape(18.dp), modifier = Modifier.fillMaxWidth().clickable { onOpen() }) {
            Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) { Icon(Icons.Default.DirectionsCar, null, tint = Mint, modifier = Modifier.size(32.dp)); Spacer(Modifier.width(12.dp)); Column(Modifier.weight(1f)) { Text(vehicle, fontWeight = FontWeight.Bold); Text("Демонстрационная карточка", color = Muted, fontSize = 12.sp) }; Icon(Icons.Default.ChevronRight, null, tint = Muted) }
        } else Text("Пока нет сохранённых автомобилей. Начните с новой проверки.", color = Muted)
        Text("В этой версии карточка хранится в памяти приложения и будет потеряна после перезапуска. Постоянное хранение добавим следующим этапом.", color = Muted, fontSize = 11.sp)
    }
}

@Composable
private fun ReportScreen(hasCar: Boolean, vehicle: String, vin: String, plate: String, count: Int, providerStatus: String, publicOffers: List<PublicOffer>, offersStatus: String, onInspect: () -> Unit, onCheck: () -> Unit) {
    val context = androidx.compose.ui.platform.LocalContext.current
    val plateOnly = vin.isBlank() && plate.isNotBlank()
    val officialSources = if (plateOnly) listOf(
        "Госуслуги — поиск по госномеру + СТС (официально)" to "https://www.gosuslugi.ru/600308/1/form",
        "Авто.ру — история по госномеру" to "https://auto.ru/history/",
        "BIP — сторонняя проверка по госномеру" to "https://bip.ru/shtrafy/proverka-avto-po-gos-nomery/",
        "AvtoVinCod — автоматическая проверка ДТП по госномеру" to "https://avtovincod.ru/docs/europrotocol/",
        "API Такси — платный доступ по заявке" to "https://www.taxi-reestr.ru/apis",
        "ФГИС Такси — дополнительная проверка" to "https://fgis-taxi.ru/"
    ) else listOf(
        "Госуслуги — проверка ТС" to "https://www.gosuslugi.ru/600308/1/form",
        "Реестр залогов ФНП" to "https://www.reestr-zalogov.ru/search/index",
        "ФССП — исполнительные производства продавца" to "https://fssp.gov.ru/iss/ip",
        "Федресурс" to "https://fedresurs.ru/",
        "РСА — проверка ОСАГО" to "https://dkbm-web.autoins.ru/dkbm-web-1.0/policyInfo.htm",
        "NHTSA — декодирование VIN" to "https://vpic.nhtsa.dot.gov/api/"
    )
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Text("Отчёт AutoProof", fontSize = 26.sp, fontWeight = FontWeight.Bold)
        if (!hasCar) {
            Text("Сначала создайте карточку автомобиля.", color = Muted)
            Button(onClick = onCheck) { Text("Начать проверку") }
        } else {
            Surface(color = Panel, shape = RoundedCornerShape(20.dp), modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Icon(Icons.Default.DirectionsCar, null, tint = Mint, modifier = Modifier.size(34.dp))
                    Text(vehicle, fontSize = 20.sp, fontWeight = FontWeight.Bold)
                    Text(if (vin.isNotBlank()) "VIN: $vin" else "Госномер: $plate · проверка без VIN", color = Muted, fontSize = 12.sp)
                    HorizontalDivider(color = Panel2)
                    Text("Статус проверки", color = Muted, fontSize = 12.sp)
                    SelectionContainer {
                        Text(providerStatus, color = if (providerStatus.startsWith("Отчёт получен")) Mint else Color(0xFFFFC56D), fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                    }
                    Text("Результат зависит от доступности источников и договора поставщика. Отсутствие записи не доказывает отсутствие события.", color = Muted, fontSize = 12.sp)
                }
            }
            if (plate.isNotBlank()) Surface(color = Panel, shape = RoundedCornerShape(18.dp), modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("Публичные объявления", fontWeight = FontWeight.Bold)
                    Text(offersStatus, color = Muted, fontSize = 12.sp)
                    if (publicOffers.isEmpty()) Text("Если объявления найдены на стороне поставщика, но ссылки отсутствуют, откройте площадки вручную. Телефоны из закрытых профилей не извлекаются.", color = Muted, fontSize = 12.sp)
                    publicOffers.forEach { offer ->
                        Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            Text(offer.title, fontWeight = FontWeight.SemiBold)
                            if (offer.details.isNotBlank()) Text(offer.details, color = Muted, fontSize = 12.sp)
                            OutlinedButton(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(offer.url))) }, modifier = Modifier.fillMaxWidth()) {
                                Text("Открыть объявление и контакты продавца", modifier = Modifier.weight(1f))
                                Icon(Icons.Default.OpenInNew, null, tint = Mint)
                            }
                        }
                    }
                    Text("Телефон отображается только если он публично опубликован продавцом на площадке. Иначе свяжитесь через встроенный чат или контакты объявления.", color = Muted, fontSize = 11.sp)
                }
            }
            Surface(color = Panel, shape = RoundedCornerShape(18.dp), modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Физический осмотр", fontWeight = FontWeight.Bold)
                    Text("Отмечено пунктов: $count", color = Mint)
                    OutlinedButton(onClick = onInspect, modifier = Modifier.fillMaxWidth()) { Text("Продолжить осмотр") }
                }
            }
            Surface(color = Panel, shape = RoundedCornerShape(18.dp), modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(if (plateOnly) "Проверка по госномеру без VIN" else "Бесплатные источники проверки", fontWeight = FontWeight.Bold)
                    Text(if (plateOnly) "Отдельно загружается история ДТП из архивов AvtoVinCod и сведения о ДТП по европротоколу. Архив ГИБДД требует автоматического определения VIN; европротокол ищется непосредственно по госномеру. Личные телефоны владельцев не раскрываются." else "Откройте реестр и выполните поиск самостоятельно. AutoProof не подменяет собой государственные сервисы.", color = Muted, fontSize = 12.sp)
                    officialSources.forEach { (label, url) ->
                        OutlinedButton(onClick = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }, modifier = Modifier.fillMaxWidth()) {
                            Text(label, modifier = Modifier.weight(1f)); Icon(Icons.Default.OpenInNew, null, tint = Mint)
                        }
                    }
                }
            }
            Surface(color = Panel2, shape = RoundedCornerShape(16.dp)) { Text("Предварительная проверка не является гарантией юридической чистоты. Отсутствие сведений в открытых источниках не доказывает отсутствие ДТП, залога или ограничений.", Modifier.padding(14.dp), color = Muted, fontSize = 12.sp) }
        }
    }
}
