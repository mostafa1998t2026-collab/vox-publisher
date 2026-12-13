FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY web ./web
COPY run.py .

ENV VOX_PUB_HOST=0.0.0.0
ENV VOX_PUB_PORT=4390
ENV TZ=Asia/Riyadh

EXPOSE 4390

CMD ["python", "run.py", "--host", "0.0.0.0", "--port", "4390", "--no-browser"]
