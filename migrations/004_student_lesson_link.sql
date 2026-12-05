-- Личная ссылка на урок для каждого ученика (например, его канал в Discord с материалами).
-- Если не задана — используется общая ссылка из настроек.
ALTER TABLE users ADD COLUMN IF NOT EXISTS lesson_link TEXT;
