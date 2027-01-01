FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium-headless-shell \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY crawler/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY crawler/*.py ./
RUN mkdir /data && chown nobody /data
ENV HOME=/tmp CRAWLER_DATA=/data
USER nobody
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=4s --start-period=10s CMD python -c "import urllib.request as u;u.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "warning"]
