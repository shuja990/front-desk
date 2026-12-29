FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd app && mkdir /data && chown app /data
USER app
ENV DATA_DIR=/data PYDANTIC_AI_NO_BANNER=1
VOLUME /data
EXPOSE 8000
# One worker on purpose: chat locks and rate limits live in memory.
CMD ["uvicorn", "frontdesk.main:app", "--host", "0.0.0.0", "--port", "8000"]
