-- Поля для Telegram-бота и индивидуальных уроков.

-- Ученики из бота могут не иметь email и пароля
ALTER TABLE users ALTER COLUMN email DROP NOT NULL;
ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL;

ALTER TABLE users ADD COLUMN IF NOT EXISTS telegram_id BIGINT UNIQUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS telegram_username TEXT;

-- Статус ученика: pending — ждёт одобрения преподавателя.
-- Уже существующие пользователи получают approved, новые по умолчанию pending.
ALTER TABLE users ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'approved';
ALTER TABLE users ALTER COLUMN status SET DEFAULT 'pending';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'users_status_check') THEN
        ALTER TABLE users ADD CONSTRAINT users_status_check
            CHECK (status IN ('pending', 'approved', 'blocked'));
    END IF;
END $$;

-- Урок = окно в расписании преподавателя. capacity = 1 для индивидуальных занятий.
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS duration_min INTEGER NOT NULL DEFAULT 60;
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS capacity INTEGER NOT NULL DEFAULT 1;
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'scheduled';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'lessons_status_check') THEN
        ALTER TABLE lessons ADD CONSTRAINT lessons_status_check
            CHECK (status IN ('scheduled', 'cancelled'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS lessons_start_at_idx ON lessons (start_at);

-- Если в старой базе start_at был без часового пояса — считаем, что время израильское
DO $$
BEGIN
    IF (SELECT data_type FROM information_schema.columns
         WHERE table_name = 'lessons' AND column_name = 'start_at') = 'timestamp without time zone' THEN
        ALTER TABLE lessons ALTER COLUMN start_at TYPE TIMESTAMPTZ
            USING start_at AT TIME ZONE 'Asia/Jerusalem';
    END IF;
END $$;

-- Запись: отмена не удаляет строку, а меняет статус (видна история)
ALTER TABLE lesson_enrollments ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active';
ALTER TABLE lesson_enrollments ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMPTZ;
ALTER TABLE lesson_enrollments ADD COLUMN IF NOT EXISTS reminded_24h BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE lesson_enrollments ADD COLUMN IF NOT EXISTS reminded_1h BOOLEAN NOT NULL DEFAULT FALSE;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'lesson_enrollments_status_check') THEN
        ALTER TABLE lesson_enrollments ADD CONSTRAINT lesson_enrollments_status_check
            CHECK (status IN ('active', 'cancelled'));
    END IF;
END $$;

-- Настройки, которые преподаватель меняет прямо в боте
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
