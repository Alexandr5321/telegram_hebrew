# Hebrew Study School

Сайт и Telegram-бот для записи на индивидуальные уроки иврита.

**Стек:** Python 3.13, Flask, aiogram 3, PostgreSQL, Nginx, Docker Compose, Ansible, Prometheus, Grafana, GitHub Actions

## Telegram-бот

### Для учеников
- Регистрация по имени, новые ученики ждут одобрения преподавателя
- 📅 **Записаться** — свободные окна на 4 недели вперёд: день → время → подтверждение
- 📚 **Мои уроки** — записи, ссылка на Zoom, отмена (не позже чем за N часов)
- Напоминания за сутки и за час до урока, со ссылкой

### Для преподавателя
- ➕ **Открыть окна** — день + время одной строкой (`10:00 11:30 18`), повтор на 4/8/12 недель; пересечения пропускаются
- 🗓 **Расписание** — неделя с именами учеников; урок можно отменить (ученик получит уведомление) или записать ученика вручную
- 👥 **Ученики** — заявки (одобрить/отклонить), список, блокировка
- 📣 **Рассылка** — текст, фото, голосовое или файл всем ученикам
- ⚙️ **Настройки** — ссылка на Zoom, длительность урока, правила отмены и записи, контакт
- Утренняя сводка уроков на день

### Запуск

1. Создайте бота у [@BotFather](https://t.me/BotFather), получите токен.
2. Скопируйте `.env.example` в `.env` и заполните `SECRET_KEY`, `TELEGRAM_BOT_TOKEN`.
3. Узнайте Telegram ID преподавателя: запустите бота с любым `TEACHER_IDS`,
   напишите ему `/myid`, впишите ID в `TEACHER_IDS` и перезапустите.
4. Запустите:

```bash
docker volume create study_school_project_postgres_data
docker network create logging_network
docker compose -f docker-compose-application.yml -p application up -d --build
docker compose -f docker-compose-application.yml -p application logs -f bot
```

Таблицы создаются автоматически: при старте бот применяет миграции из `migrations/`.

### Через Ansible

Добавьте в `ansible/secrets.yml` (`ansible-vault edit secrets.yml`) переменные
`telegram_bot_token` и `teacher_ids` (и при желании `postgres_password`), затем:

```bash
cd ansible
ansible-playbook -i inventory.ini playbook.yml --ask-become --ask-vault-pass
```

## Остальная инфраструктура

- HTTPS через Nginx (reverse proxy + SSL)
- Централизованные логи (Nginx → rsyslog): `docker-compose-logging.yml`
- Мониторинг cAdvisor → Prometheus → Grafana: `docker-compose-monitoring.yml`
- CI на GitHub Actions: тесты на PostgreSQL, сборка образа, проверка Compose

## Структура

```
app/          — сайт на Flask
bot/          — Telegram-бот
  handlers/   — common (регистрация, команды), student, teacher
  repo.py     — все SQL-запросы бота
  scheduler.py— напоминания и утренняя сводка
migrations/   — схема базы (применяется ботом при старте)
tests/        — pytest; тестам базы нужен TEST_DATABASE_URL
ansible/      — плейбук развёртывания
```

## Тесты

```bash
pip install -r requirements.txt -r requirements-dev.txt
docker run -d --rm -p 5433:5432 -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=bot_test postgres:16
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/bot_test SECRET_KEY=test python -m pytest
```
