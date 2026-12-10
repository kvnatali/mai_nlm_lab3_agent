# Навык: добавление поля в форму

Конструктор: `createStepsConstructor` (`ALLOWED_PLUGIN_ID`). Работает только с этим
конструктором: остальные доступны лишь на чтение.

## Когда применять

Пользователь просит добавить новое поле, ввод, выбор из списка, таблицу или разделитель
в существующий шаг формы.

## Порядок действий

1. `outline_form(form_type)` — найти целевой шаг и посмотреть, какие `name` уже заняты.
2. `search_docs("<тип виджета> атрибуты")` — уточнить обязательные поля виджета.
3. `get_form_config(form_type, step_name="<шаг>")` — получить JSON шага целиком.
4. Собрать новый компонент и вставить в `step["components"]` (массив, порядок = порядок на экране).
5. `propose_change(form_type, new_config_json, summary)` — обязательно.
6. Ошибки валидатора исправлять до `status: "ok"`.
7. Остановиться и показать пользователю `diff_text`. `apply_change` — только после явного «да».

## Генерация `name`

* `camelCase`, начинается со строчной буквы: `roleName`, `targetDatabase`, `uzTemplate`.
* Только латиница, цифры и `_`: `inputLogin`, `db_name_edit`.
* Не повторяет существующие имена **в пределах шага**. Одинаковые имена в разных шагах
  допустимы, но валидатор выдаст предупреждение — лучше избегать.
* Отражает смысл поля, а не тип виджета. `roleName` лучше, чем `select1`.
* Не переименовывайте существующие компоненты без явной просьбы: на `name` ссылаются
  `componentsConditions`, `contextMapper` и `targets`.

## Выбор `allowedComponentType`

| Задача | Виджет | Обязательные поля |
|---|---|---|
| текст | `custom-input` | `type: "text"`, `disabled`, `defaultValue`, `defaultValueScriptId`, `contextMapper`, `staticValueMapper`, `validation` |
| выбор из списка | `select` | `type: "select"`, `dataSource`, `required`, `enableClear`, `disabled` |
| радиокнопки | `select` | то же, но `type: "radio"`, опционально `orientation` |
| множественный выбор | `select-multiple` | `contextMapper`, `scriptId`, `multiField` |
| выбор подразделения | `unit` | `startUnitName`, `selectUnitStrategy`, `responsibleType`, `allowTypesName`, `multiple`, `contextMapper` |
| таблица | `table-with-paginator` | `codeHeaders`, `data`, `getHeadersStrategy`, `infoColumn`, `notEmptyItems` |
| разделитель | `custom-divider` | `text`, `textPosition`, `lineColor`, `lineWeight`, `mt`, `mb` |
| чекбокс | `checkbox` | `initialValue`, `useScript`, `contextMapper` |

Набор полей виджета копируйте из уже существующего компонента того же типа в этой форме —
он гарантированно совместим с рантаймом.

## `validationStrategy` шага

Не трогайте, если не просили. В эталонных формах стоит `"backEnd"` — валидация на сервере
через `validationScriptId`. Менять на клиентскую стратегию означает, что серверная проверка
перестанет вызываться.

## Привязка `targets`

`targets` живут на уровне `wizard`, а не шага:

```json
"targets": {
  "targetObject": "return context?.accounts?.map((acc) => acc?.name) || [];",
  "targetSubject": "return context?.detailsStep?.unit?.value || \"\";"
}
```

Добавляйте поле в `targets` только если пользователь просит, чтобы заявка в списке
показывала это значение. Обе функции — тела функций с `return`.

## Частые ошибки

* Компонент добавлен в корень шага, а не в `components[]` — так делают формы **старого**
  конструктора, в новом это не работает.
* Поле `options` для `select` — такого поля нет, список задаётся через `dataSource`.
* Забыт `"required": false` у `select` — валидатор схемы пропустит, но рантайм ждёт поле.
* Новый `name` совпал с существующим — `propose_change` не заметит, но форма сломается
  в рантайме. Сверяйтесь с `outline_form`.
