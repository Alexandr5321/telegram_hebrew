-- Баланс уроков, заявки на оплату, списание после урока.
-- 1 урок = 60 минут: урок на 90 минут стоит 1.5 урока.

ALTER TABLE users ADD COLUMN IF NOT EXISTS balance NUMERIC(8, 2) NOT NULL DEFAULT 0;

-- completed — урок прошёл, уроки списаны (charged — сколько именно)
ALTER TABLE lesson_enrollments DROP CONSTRAINT IF EXISTS lesson_enrollments_status_check;
ALTER TABLE lesson_enrollments ADD CONSTRAINT lesson_enrollments_status_check
    CHECK (status IN ('active', 'cancelled', 'completed'));
ALTER TABLE lesson_enrollments ADD COLUMN IF NOT EXISTS charged NUMERIC(6, 2);
ALTER TABLE lesson_enrollments ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ;

-- Все движения баланса: покупки (pending → paid/rejected) и ручные корректировки учителя
CREATE TABLE IF NOT EXISTS payments (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    lessons     NUMERIC(8, 2) NOT NULL,          -- может быть отрицательным у корректировки
    amount      NUMERIC(10, 2) NOT NULL DEFAULT 0, -- сумма в долларах
    kind        TEXT NOT NULL DEFAULT 'purchase' CHECK (kind IN ('purchase', 'adjustment')),
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'rejected')),
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS payments_status_idx ON payments (status);
