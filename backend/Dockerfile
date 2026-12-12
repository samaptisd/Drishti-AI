FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Collect static files at build time
RUN python manage.py collectstatic --noinput || true

# Cloud Run sends traffic to $PORT; daphne serves HTTP+WebSocket (ASGI)
CMD exec daphne -b 0.0.0.0 -p ${PORT:-8000} config.asgi:application
