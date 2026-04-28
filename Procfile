web: gunicorn playto.wsgi:application --workers 2 --bind 0.0.0.0:$PORT
worker: celery -A playto worker --loglevel=info
beat: celery -A playto beat --loglevel=info
