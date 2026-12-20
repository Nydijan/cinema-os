ARG BUILD_ARCH=amd64
FROM ghcr.io/home-assistant/${BUILD_ARCH}-base-python:3.13-alpine3.22

WORKDIR /opt/cinema_os
COPY requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt

COPY app ./app

ENV PYTHONUNBUFFERED=1 \
    CINEMA_DATA=/data
EXPOSE 8099
# Keine Proxy-Header übernehmen: die App prüft die echte Gegenstelle (nur der Ingress-Proxy 172.30.32.2).
CMD ["python3", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8099", "--no-proxy-headers"]
