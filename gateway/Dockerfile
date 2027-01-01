FROM python:3.12-slim
WORKDIR /srv
COPY gateway/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY gateway/main.py .
USER nobody
EXPOSE 8005
HEALTHCHECK --interval=15s --timeout=4s --start-period=5s CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8005/health')"
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8005", "--log-level", "warning"]
