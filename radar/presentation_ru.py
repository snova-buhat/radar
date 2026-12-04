"""Russian presentation labels; original registry/API values remain unchanged."""
import re
from .models import AREA_LABELS,MODALITY_LABELS,STATUS_LABELS,PHASE_LABELS

LABELS={**AREA_LABELS,**MODALITY_LABELS,**STATUS_LABELS,**PHASE_LABELS,
 'e1':'Ранняя I','Early I':'Ранняя I',
 'overall_survival':'общая выживаемость','progression_free':'выживаемость без прогрессирования',
 'response_rate':'частота объективного ответа','hba1c':'гликированный гемоглобин (HbA1c)',
 'weight_loss':'снижение массы тела','lvef':'фракция выброса левого желудочка',
 'fev1':'объём форсированного выдоха за первую секунду','viral_load':'вирусная нагрузка',
 'symptom_score':'оценка выраженности симптомов','biomarker_change':'изменение биомаркеров',
 'safety':'безопасность','unspecified':'конечная точка не классифицирована',
 'comparable':'сопоставимо','partial':'частично сопоставимо','not_comparable':'несопоставимо',
 'insufficient_data':'недостаточно данных','rankable_provisional':'предварительная оценка рассчитана',
 'blocked_by_gate':'оценка заблокирована обязательной проверкой',
 'clinical_maturity':'клиническая зрелость','evidence_quality':'качество доказательств',
 'medical_need':'неудовлетворённая медицинская потребность','differentiation':'дифференциация',
 'competition_window':'конкуренция и окно выхода','commercial_feasibility':'коммерческая реализуемость',
 'strategy_fit':'соответствие стратегии','identified_molecule':'идентичность молекулы',
 'clinical_context_present':'определённость клинической когорты','source_traceable':'проверяемость источника',
 'negative_signal_not_dominant':'отсутствие доминирующих отрицательных событий',
 'clinical_status_known':'известный клинический статус','no_phase_regression':'отсутствие снижения фазы',
 'no_unreviewed_negative_signal':'отсутствие непроверенных отрицательных сигналов',
 'official':'официальный источник','licensed':'лицензированные данные','derived':'производная оценка',
 'assumption':'допущение','illustrative':'демонстрационные данные','missing':'нет данных',
 'low':'низкая','medium':'средняя','high':'высокая','none':'не определена','UNKNOWN':'не указан',
 'clinicaltrials_gov':'Реестр клинических исследований США (ClinicalTrials.gov)',
 'jrct':'Японский реестр клинических исследований (jRCT)',
 'cde_chictr':'Китайские реестры клинических исследований (CDE/ChiCTR)',
 'protocolSection.contactsLocationsModule.locations.country':'страны фактических площадок в записи реестра',
 'manual_import_countries':'страны площадок из ручного импорта',
 'legacy_countries_field_unverified':'страны из старого поля; происхождение не подтверждено',
 'first_line':'первая линия','second_line':'вторая линия','third_line_plus':'третья и последующие линии',
 'maintenance':'поддерживающая терапия','adjuvant':'адъювантная терапия','neoadjuvant':'неоадъювантная терапия',
 'refractory':'рефрактерное заболевание',
}
_COUNTRIES='''Antigua and Barbuda|Антигуа и Барбуда
Argentina|Аргентина
Armenia|Армения
Australia|Австралия
Austria|Австрия
Bangladesh|Бангладеш
Barbados|Барбадос
Belarus|Беларусь
Belgium|Бельгия
Benin|Бенин
Bolivia|Боливия
Bosnia and Herzegovina|Босния и Герцеговина
Botswana|Ботсвана
Brazil|Бразилия
Bulgaria|Болгария
Burkina Faso|Буркина-Фасо
Burma|Мьянма
Cameroon|Камерун
Canada|Канада
Chile|Чили
China|Китай
Colombia|Колумбия
Croatia|Хорватия
Cyprus|Кипр
Czechia|Чехия
Côte d’Ivoire|Кот-д’Ивуар
Democratic Republic of the Congo|Демократическая Республика Конго
Denmark|Дания
Dominican Republic|Доминиканская Республика
Egypt|Египет
El Salvador|Сальвадор
Estonia|Эстония
Eswatini|Эсватини
Ethiopia|Эфиопия
Finland|Финляндия
France|Франция
French Guiana|Французская Гвиана
Gabon|Габон
Georgia|Грузия
Germany|Германия
Ghana|Гана
Greece|Греция
Guatemala|Гватемала
Haiti|Гаити
Honduras|Гондурас
Hong Kong|Гонконг
Hungary|Венгрия
Iceland|Исландия
India|Индия
Indonesia|Индонезия
Iran|Иран
Iraq|Ирак
Ireland|Ирландия
Israel|Израиль
Italy|Италия
Jamaica|Ямайка
Japan|Япония
Jersey|Джерси
Jordan|Иордания
Kazakhstan|Казахстан
Kenya|Кения
Kuwait|Кувейт
Laos|Лаос
Latvia|Латвия
Lebanon|Ливан
Liberia|Либерия
Libya|Ливия
Lithuania|Литва
Luxembourg|Люксембург
Madagascar|Мадагаскар
Malawi|Малави
Malaysia|Малайзия
Mali|Мали
Mauritius|Маврикий
Mexico|Мексика
Moldova|Молдова
Mongolia|Монголия
Montenegro|Черногория
Netherlands|Нидерланды
New Zealand|Новая Зеландия
Nigeria|Нигерия
North Macedonia|Северная Македония
Northern Mariana Islands|Северные Марианские острова
Norway|Норвегия
Oman|Оман
Pakistan|Пакистан
Palestinian Territories|Палестинские территории
Panama|Панама
Paraguay|Парагвай
Peru|Перу
Philippines|Филиппины
Poland|Польша
Portugal|Португалия
Puerto Rico|Пуэрто-Рико
Qatar|Катар
Republic of the Congo|Республика Конго
Romania|Румыния
Russia|Россия
Russian Federation|Россия
Rwanda|Руанда
Saudi Arabia|Саудовская Аравия
Senegal|Сенегал
Serbia|Сербия
Sierra Leone|Сьерра-Леоне
Singapore|Сингапур
Slovakia|Словакия
Slovenia|Словения
South Africa|ЮАР
South Korea|Южная Корея
Spain|Испания
Sri Lanka|Шри-Ланка
Sweden|Швеция
Switzerland|Швейцария
Syria|Сирия
Taiwan|Тайвань
Tanzania|Танзания
Thailand|Таиланд
The Gambia|Гамбия
Trinidad and Tobago|Тринидад и Тобаго
Tunisia|Тунис
Turkey (Türkiye)|Турция
Turkey|Турция
Uganda|Уганда
Ukraine|Украина
United Arab Emirates|ОАЭ
United Kingdom|Великобритания
United States|США
Uzbekistan|Узбекистан
Vietnam|Вьетнам
Zambia|Замбия
Zimbabwe|Зимбабве'''
LABELS.update(dict(line.split('|',1) for line in _COUNTRIES.splitlines()))

def label(value):
    if value is None: return 'нет данных'
    return LABELS.get(str(value),str(value))

def text(value):
    """Translate controlled codes embedded in our explanations, not source prose."""
    result=str(value or '')
    keys=sorted((k for k in LABELS if '_' in k),key=len,reverse=True)
    if keys:
        result=re.sub(r'(?<![\w])(?:'+ '|'.join(re.escape(k) for k in keys)+r')(?![\w])',lambda m:LABELS[m.group()],result)
    return result.replace('Score','Балл').replace('score','балл').replace('legacy:','старые данные:')
