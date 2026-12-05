FROM python:3.12-alpine
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV HOST=0.0.0.0 PORT=8080 DATA_DIR=/data OUT_DIR=/out
VOLUME ["/data", "/out"]
EXPOSE 8080
CMD ["python3", "-u", "app/server.py"]
