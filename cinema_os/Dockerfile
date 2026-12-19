ARG BUILD_FROM
FROM ${BUILD_FROM}

WORKDIR /opt/cinema_os
COPY requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt

COPY app ./app

ENV PYTHONUNBUFFERED=1 \
    CINEMA_DATA=/data
EXPOSE 8099
CMD ["python3", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8099", "--proxy-headers", "--forwarded-allow-ips", "*"]
