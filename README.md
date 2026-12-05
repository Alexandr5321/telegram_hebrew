# Hebrew Study School

Сайт и Telegram-бот для записи на индивидуальные уроки иврита.

**Стек:** Python 3.13, Flask, aiogram 3, PostgreSQL, Nginx, Docker Compose, Ansible, Prometheus, Grafana, GitHub Actions

## Telegram-бот

### Для учеников
- Регистрация по имени, новые ученики ждут одобрения преподавателя
- 📦 **Купить уроки** — пакеты 1/5/10/20 или любое количество, скидка от N уроков; заявка уходит преподавателю, ученик видит реквизиты для оплаты
- 💰 **Баланс** — оплачено, занято под записи, свободно; долг, если баланс ушёл в минус
- 📅 **Записаться** — свободные окна на 4 недели вперёд; без оплаченного баланса запись не пройдёт (отключается в настройках)
- 📚 **Мои уроки** — записи, ссылка на Zoom, отмена (не позже чем за N часов)
- 📜 **История** — прошедшие уроки и пополнения
- Напоминания за сутки и за час; после урока — сообщение о списании и остатке

1 урок = 60 минут: занятие на 90 минут списывает 1.5 урока.

### Для преподавателя
- ➕ **Открыть окна** — день + время одной строкой (`10:00 11:30 18`), длительность (45/60/90), повтор на 4/8/12 недель
- 🗓 **Расписание** — неделя с именами и балансами; отмена урока (ученик получит уведомление) или запись ученика вручную
- 👥 **Ученики** — заявки, балансы, карточка ученика: изменить баланс (`+5 наличными`, `-1 пропуск`), личная ссылка на урок (например, канал ученика в Discord), блокировка
- 💳 **Оплаты** — подтвердить/отклонить заявки на покупку (кнопки приходят и в уведомлении)
- 📣 **Рассылка** — текст, фото, голосовое или файл всем ученикам
- ⚙️ **Настройки** — цена ($), скидка, реквизиты оплаты, обязательность баланса, Zoom, правила отмены и записи
- Автосписание уроков после занятия, утренняя сводка уроков на день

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
