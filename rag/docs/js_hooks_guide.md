# JS-хуки в конфигах форм IAM

Все скрипты — **тела функций** (содержат `return`), а не выражения. Конструктор оборачивает
их сам. Если написать `() => ...` или `context => ...`, скрипт упадёт.

Работает не весь современный JS: парсер не понимает optional chaining `?.` и nullish
coalescing `??` в части контекстов. Валидатор помечает такие места как неподдерживаемый
синтаксис. Если есть выбор — пишите `context && context.step && context.step.field`.

## `showIf` шага

```json
"showIf": { "enabled": true, "condition": "return context?.detailsStep?.unit?.value" }
```

* `enabled: false` — условие выключено, шаг показывается всегда. Это нормальное состояние
  по умолчанию, а не признак ошибки.
* `condition` — тело функции без аргументов; `context` приходит извне.
* Тип `showIf` в схеме — строка, объект, bool или null. Используйте объект.

## `componentsConditions` шага

Объект «имя компонента → JS-строка». Возвращает `true` — компонент виден.

```json
"componentsConditions": {
  "details": "const kind = context?.main?.requestKind?.value;\nif (!kind) { return null; }\nreturn kind === \"extended\";",
  "unit": null
}
```

* Значение `null` или `""` — условия нет, компонент виден всегда.
* Ключи здесь **могут** содержать имена, которых нет среди `components` шага. Валидатор
  выдаёт по этому предупреждение, а не ошибку. Проверяйте
  имя глазами — если компонент переименован, условие перестанет работать молча.

## `contextMapper` компонента

Готовит параметры для `dataSource` или `validation`. Это тело функции, возвращающее объект
(или `null`, если параметров ещё нет).

```json
"contextMapper": "const unitId = context?.detailsStep?.unit?.unit?.Id;\nif (!unitId) { return null; }\nreturn { unitId: unitId }"
```

`return null` — нормальный способ сказать «данные ещё не готовы»: источник не вызывается.

## `dataSource`

```json
"dataSource": { "type": "script", "scriptId": "<uuid>", "contextMapper": "<js>" }
```

`scriptId` — id серверного скрипта. Выдумывать его нельзя: он берётся из существующего
компонента или из задачи. Пустая строка + `contextMapper` — статический источник.

## `validation`

```json
"validation": { "scriptId": "<uuid>", "contextMapper": "<js>" }
"validation": { "scriptId": null, "unique": true }
```

`unique: true` — проверка уникальности значения средствами конструктора.

## `onFormChange.script`

Вызывается при любом изменении формы. `context.changes` содержит изменившиеся поля.

```js
console.log('rebuild Start', context?.changes);
if (context?.changes?.stend?.Unit) {
    console.log('rebuildUnit before', context);
}
```

### Правила безопасного обработчика

1. **Реагируйте только на свои поля.** Проверяйте `context.changes.<step>.<field>` в начале;
   иначе обработчик сработает на каждое изменение и пересчитает всё лишнее.
2. **Не меняйте поле, на которое сами подписаны.** Установка `context.stend.unit.value` внутри
   ветки `if (context.changes.stend.unit)` даёт бесконечный цикл обновления.
3. **Сбрасывайте зависимые значения явно.** Если сменился ресурс, обнулите зависимую роль,
   иначе останется значение от прошлого выбора.
4. **Пишите в `context.form.controls.<step>.controls.<name>.controls.value`** — именно так
   адресуется поле. Обращение через `context.<step>.<name>.value` только читает.
5. **Ничего не возвращайте.** `onFormChange.script` — процедура, результат игнорируется.

```js
// Сброс зависимых полей при смене ресурса
if (context && context.changes && context.changes.stend && context.changes.stend.Unit) {
    const controls = context.form.controls.stend.controls;
    controls.UZ_type.controls.value.reset();
    controls.is_pam.controls.value.reset();
}
```

## Перекрёстные ссылки

`context.<step_name>.<component_name>` — обращение из одного шага к другому.

* `step_name` — значение `wizard.steps[].name`, не `label`.
* `component_name` — `name` компонента, не `label`.
* Имена **регистрозависимы**. `context.detailsStep.Unit` и `context.detailsStep.unit` — разные
  поля. Имена компонентов в JS регистрозависимы: если компонент объявлен как `unit`,
  а скрипт обращается к `Unit`, и значение всегда `undefined`.
* В формулах условий также доступен `context?.form?.controls...` для записи.
