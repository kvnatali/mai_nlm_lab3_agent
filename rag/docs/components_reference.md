# Справочник компонентов конструктора `createStepsConstructor`

Документ описывает атрибуты компонентов демонстрационного конструктора
`demo_forms|FormModule|createStepsConstructor`; примеры взяты из форм в `data/demo_forms/`. Не выдумывайте
поля, которых здесь нет: валидатор формы пропускает лишние ключи, но рантайм их не читает.

## Структура формы

```
{
  "wizard": {
    "type": null,                 // у форм нового конструктора обычно null
    "label": "Название формы",
    "steps": [ { ...шаг... } ],   // массив, порядок = порядок отображения
    "targets": { "targetObject": "<js>", "targetSubject": "<js>" },
    "onFormChange": { "script": "<js>" }
  }
}
```

Обёртка `wizard` обязательна. Конфиг без неё (`steps` в корне) валидатор примет, но
инструменты правки рассчитаны на обёрнутый вид.

### Шаг (`wizard.steps[]`)

| Поле | Обязательно | Тип | Назначение |
|---|---|---|---|
| `name` | да | string, `^[A-Za-z_][A-Za-z0-9_\- ]*$` | имя шага, ключ для `context.<step>` |
| `label` | да | string | заголовок шага |
| `components` | да | array | компоненты шага |
| `showIf` | нет | `{"enabled": bool, "condition": "<js>"}` | условное отображение шага |
| `componentsConditions` | нет | object `{имя: <js-строка>}` | условия видимости отдельных компонентов |
| `validationStrategy` | нет | string, обычно `"backEnd"` | где валидируется шаг |
| `scriptValidation` | нет | `<js>` | тело JS-валидации |
| `scriptContextMapper` | нет | `<js>` | контекст для скрипта валидации |
| `validationScriptId` | нет | string (uuid или `""`) | id серверного скрипта |
| `validationScriptLevels`, `validationScriptResultType` | нет | — | настройки серверной валидации |
| `storeMessagesToFields` | нет | object | раскладка сообщений по полям |
| `footer`, `header`, `additionalInfo` | нет | object | служебные |

## Общие атрибуты любого компонента

| Поле | Обязательно | Примечание |
|---|---|---|
| `name` | **да** | уникально в пределах шага; `camelCase` |
| `label` | почти всегда | подпись; отсутствует у `custom-divider`/таблиц |
| `allowedComponentType` | да (новый конструктор) | тип виджета, см. таблицу ниже |
| `componentType` | часто дублирует | имя шаблона; для валидатора достаточно любого из двух |
| `type` | для `select`/`custom-input` | способ ввода: `text`, `radio`, `select` |
| `disabled` | часто | bool |
| `allowEdit` | часто | bool |
| `required` | у `select` | если true — поле обязательно |
| `labelHint` | часто | подсказка под полем |
| `validation` | часто | `{"scriptId": "<uuid>", "contextMapper": "<js>"}` или `{"scriptId": null, "unique": true}` |
| `contextMapper` | часто | `<js>`: готовит контекст для `dataSource`/`validation` |
| `staticValueMapper` | у `custom-input` | `<js>` статический маппер значения |
| `multiField` | у таблиц | bool |
| `showIf` | редко | то же, что у шага |

## Типы виджетов

### `select`

Выпадающий список или радиокнопки. Самый частый виджет (17 из 65).

Обязательные: `name`, `label`, `dataSource`, `type`, `required`, `enableClear`, `disabled`.

```json
{
  "name": "roleTemplate",
  "label": "Шаблон роли",
  "allowedComponentType": "select",
  "componentType": "select",
  "type": "select",
  "required": true,
  "enableClear": true,
  "disabled": false,
  "dataSource": {
    "type": "script",
    "scriptId": "01a1d3f7-ca65-7030-b135-0a82d914b25c",
    "contextMapper": "const unitId = context.stend?.Unit?.unit?.Id;\nif (!unitId) { return null; }\nreturn { unitId: unitId }"
  },
  "labelHint": "Выберите шаблон"
}
```

* `type: "select"` — выпадающий список, `type: "radio"` — радиокнопки. Разница только в подаче.
* `dataSource.type: "script"` + `scriptId` — данные приходят из серверного скрипта;
  `contextMapper` готовит ему параметры. Пустой `scriptId` с `contextMapper` означает статический источник.
* `orientation` (`horizontal`/`vertical`) — только для `type: "radio"`.

### `custom-input`

Текстовое поле. Обязательные: `name`, `label`, `type`, `disabled`, `defaultValue`,
`defaultValueScriptId`, `contextMapper`, `staticValueMapper`, `validation`.

```json
{
  "name": "roleName",
  "label": "Имя роли",
  "allowedComponentType": "custom-input",
  "type": "text",
  "disabled": false,
  "defaultValue": "",
  "defaultValueScriptId": "",
  "contextMapper": "console.log(context); return context;",
  "staticValueMapper": "",
  "validation": {
    "scriptId": "bc996049-0597-424c-b08f-46d7123dac74",
    "contextMapper": "return { config: \"ipa-role\", formSubtype: \"roleAS\", fieldName: \"roleName\", value: context?.rightsStep?.roleName?.value }"
  }
}
```

### `unit`

Выбор организации или подразделения. Обязательные: `name`, `label`, `startUnitName`,
`selectUnitStrategy`, `responsibleType`, `allowTypesName`, `multiple`, `disabled`, `contextMapper`.

```json
{
  "name": "unit",
  "label": "Подразделение",
  "allowedComponentType": "unit",
  "startUnitName": [],
  "selectUnitStrategy": "Owned",
  "responsibleType": ["admin"],
  "allowTypesName": ["Environment", "Infra-IT"],
  "multiple": false,
  "disabled": false,
  "contextMapper": "console.log(context); return {};"
}
```

Рантайм обращается к выбранному значению как `context.<step>.<name>.unit.Id`
(объект `.unit`), а не `.value` — это частая ошибка в JS-скриптах.

### `custom-divider`

Визуальный разделитель. Не имеет `allowedComponentType` в большинстве форм, только
`componentType`; поля: `lineColor`, `lineWeight`, `textPosition`, `text`, `mt`, `mb`.

```json
{
  "name": "divider1",
  "componentType": "custom-divider",
  "text": "Параметры доступа",
  "textPosition": "center",
  "lineColor": "#d1d5db",
  "lineWeight": 1,
  "mt": 16,
  "mb": 16
}
```

### `select-resources`

Выбор ресурсов (кластер, БД, сервис). Поля: `canChangeType`, `defaultSelectType`,
`policySelectType`, `staticSelectType`, `notEmpty`.

### `select-global-rights`

Выдача глобальных прав. Много полей: `addButtonText`, `addGlobalRightConfig`,
`addGlobalRightScript`, `addGlobalRightsButtonText`, `addGlobalRightsLabel`,
`addGlobalRightsValidation`, `currentState`, `dynamicFilter`, `findGlobalRightsScriptConfig`,
`getCurrentRightsScriptConfig`, `globalRightsRequired`, `headers`, `objectRightsRequired`,
`rule`, `types`. Копируйте структуру целиком из существующего компонента формы.

### `table-with-paginator`

Таблица с постраничным выводом. Поля: `codeHeaders`, `data`, `getHeadersStrategy`,
`infoColumn`, `notEmptyItems`, опционально `headers`, `multiField`, `allowEdit`.

### `table-with-checkbox-action`

Таблица с чекбоксами и действием. Поля: `checkedTarget`, `codeHeaders`, `hideAdminOption`,
`requiredError`, `rule`, `script`, `types`, `warningText`, `validation`.

### `readonly-table`

Только чтение. Поля: `data`, `headers`, `source`, `multiField`.

### `select-multiple`, `select-tabled`

Множественный выбор и выбор из таблицы. Оба используют `contextMapper` +
`scriptId`; `select-tabled` дополнительно `required`, `enableClear`, `allowEdit`.

### `add-components-button`

Кнопка добавления строк/компонентов. Поля: `config`, `defaultCount`, `validation`
(обычно `{"scriptId": null, "unique": true}`).

### `owner`

Владелец. Поля: `ownerTypeIds` (массив id типов).

### `secman`

Хранилище секретов. Поля: `autoResources`, `defaultEngine`, `engines`, `resources`.

### `checkbox`

Поля: `initialValue`, `useScript`, `contextMapper`, `disabled`, `labelHint`.

### `text-with-prefix`

Поля: `prefix`, `caseType`, `validation`, `labelHint`.

## Чего в схеме НЕТ

Не добавляйте эти поля — они не из нового конструктора:

* `options`, `placeholder` — списки задаются через `dataSource`, подсказка через `labelHint`;
* `defaultValue` у `select` — значение по умолчанию задаётся скриптом `dataSource`;
* `componentsConditions` внутри компонента — только на уровне шага или через `showIf`;
* `targets` у компонента — только на уровне `wizard`.

## Связанные документы

* `js_hooks_guide.md` — `showIf`, `componentsConditions`, `contextMapper`, `onFormChange.script`.
* Навыки `add_field`, `add_wizard_step`, `add_visibility_rule`, `add_on_form_change`,
  `migrate_legacy_form` — пошаговые сценарии.
