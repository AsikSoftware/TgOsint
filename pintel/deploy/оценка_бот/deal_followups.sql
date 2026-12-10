-- Исход сделки без выкупа: когда бот спросил оценщика «клиент вернулся?», сколько раз и что
-- ответили (kiosk_followup.py). Одна таблица, код Оценки её не трогает.
-- Ставить сначала на pintel_ocenka_test. Файл можно запускать повторно.
-- Время — алматинское без пояса, как в devices.created.
CREATE TABLE IF NOT EXISTS deal_followups (
    device_id    INTEGER PRIMARY KEY REFERENCES devices (id) ON DELETE CASCADE,
    asked_at     TIMESTAMP,                      -- когда спросили последний раз
    asked_count  INTEGER NOT NULL DEFAULT 0,     -- сколько раз спрашивали (не больше трёх)
    ask_again_at TIMESTAMP,                      -- когда спросить снова («ещё думает», молчание)
    answer       VARCHAR(16),                    -- 'lost' — не вернулся; 'auto' — закрыта сама через 7 дней
    answered_at  TIMESTAMP
);
