-- Создание ограниченного пользователя БД для ИИ-агента FormSmith
-- Отдельные хранимые процедуры не требуются: история изменений фиксируется
-- существующим триггером БД (AFTER INSERT OR UPDATE -> DocumentFormTreeHistory).

-- 1. Создаём отдельного пользователя
CREATE USER formsmith_agent WITH PASSWORD 'CHANGE_ME_STRONG_PASSWORD';

-- 2. Разрешаем подключение к базе и доступ к схеме
GRANT CONNECT ON DATABASE <DB_NAME> TO formsmith_agent;
GRANT USAGE ON SCHEMA "<DB_SCHEMA>" TO formsmith_agent;

-- 3. Минимальные права на основную таблицу форм:
-- Только чтение (SELECT) и обновление ТОЛЬКО колонки "Config" (без DELETE, INSERT и правки других полей)
GRANT SELECT ON TABLE "<DB_SCHEMA>"."DocumentFormTree" TO formsmith_agent;
GRANT UPDATE ("Config") ON TABLE "<DB_SCHEMA>"."DocumentFormTree" TO formsmith_agent;

-- 4. Права для срабатывания триггера истории при UPDATE
GRANT SELECT, INSERT ON TABLE "<DB_SCHEMA>"."DocumentFormTreeHistory" TO formsmith_agent;
GRANT USAGE, SELECT ON SEQUENCE "<DB_SCHEMA>"."DocumentFormTreeHistory_HistoryId_seq" TO formsmith_agent;