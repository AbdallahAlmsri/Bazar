FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PORT=8082
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py .
EXPOSE 8082
CMD ["python", "app.py"]