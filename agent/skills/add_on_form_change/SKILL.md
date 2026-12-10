# Навык: обработчик `onFormChange`

Скрипт `wizard.onFormChange.script` вызывается при **любом** изменении формы. Ошибка здесь
дороже всего: она либо ломает форму целиком, либо уводит её в бесконечный цикл обновления.

## Когда применять

Пользователь просит «при смене ресурса подтягивать список», «сбрасывать выбор при
изменении типа», «пересчитывать поля при вводе».

## Что приходит в скрипт

* `context.changes` — только изменившиеся поля: `context.changes.<step>.<component>`.
* `context.form.controls.<step>.controls.<component>.controls.value` — **запись** значения.
  Чтение идёт через `context.<step>.<component>`.
* Сам `context` — весь контекст формы.

## Правила безопасного обработчика

1. **Выходить сразу, если изменилось не ваше поле.**

   ```js
   if (!context || !context.changes || !context.changes.stend || !context.changes.stend.Unit) {
       return;
   }
   ```

   Без этой проверки обработчик сработает на каждое нажатие клавиши в любом поле.

2. **Не писать в поле, на которое сами подписаны.** Запись в `changes.stend.Unit` внутри
   ветки `if (context.changes.stend.Unit)` порождает новое изменение, снова входит
   в обработчик и зацикливается. Пишите только в **производные** поля.

3. **Сбрасывать зависимые значения явно.** Сменился ресурс — обнулите зависимую роль,
   иначе останется значение от прошлого выбора:

   ```js
   if (context.changes.stend && context.changes.stend.Unit) {
       const controls = context.form.controls.stend.controls;
       controls.roleTemplate.controls.value.reset();
       controls.roleName.controls.value.reset();
   }
   ```

4. **Проверять существование перед обращением.** `context.form.controls.stend` есть не всегда:
   шаг может быть скрыт условием.

5. **Ничего не возвращать.** Результат скрипта игнорируется.

6. **Не писать в консоль без нужды.** `console.log` остаётся в боевом конфиге; допустим
   при отладке, но в итоговом изменении его лучше убрать.

## Шаблон

```js
console.log('onFormChange', context && context.changes);

// Реагируем только на смену ресурса
if (!context || !context.changes || !context.changes.stend) {
    return;
}
if (!context.changes.stend.Unit) {
    return;
}

// Сбрасываем зависимые поля, чтобы не остались значения от прошлого выбора
const step = context.form && context.form.controls && context.form.controls.stend;
if (!step || !step.controls) {
    return;
}
if (step.controls.roleTemplate) {
    step.controls.roleTemplate.controls.value.reset();
}
if (step.controls.roleName) {
    step.controls.roleName.controls.value.reset();
}
```

## Порядок действий

1. `get_form_config(form_type)` — прочитать текущий `onFormChange.script` целиком.
   Скорее всего он уже что-то делает, и это надо сохранить.
2. `search_docs("onFormChange защита от бесконечного цикла")` — сверить паттерн.
3. Дописать ветку **внутрь** существующего скрипта, не заменяя его.
4. Помнить: `?.` и `??` поддерживаются не везде. Безопаснее явные проверки через `&&`.
5. `propose_change(...)` — валидатор проверит синтаксис JS как тела функции.
6. Если `propose_change` вернул ошибку синтаксиса — исправить и повторить, пока не станет `ok`.
7. Остановиться, показать `diff_text`.

## Частые ошибки

* Скрипт написан стрелочной функцией `(context) => {...}` — падение, нужен блок с `return`.
* Нет проверки `context.changes` — падение на первом же рендере, когда изменений нет.
* Запись в собственное поле — бесконечный цикл, форма зависает.
* Обращение к `context.stend.unit` без проверок — `TypeError`, если шаг не отрисован.
* `reset()` вызван у несуществующего контрола — исключение, весь обработчик прерывается.
