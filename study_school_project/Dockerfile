FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .

RUN pip install -r requirements.txt

COPY . .

# Один образ на сайт и бота: бот запускается командой `python3 -m bot` (см. docker-compose)
CMD [ "python3", "run.py" ]
