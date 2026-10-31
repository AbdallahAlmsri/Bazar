FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PORT=8081
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
EXPOSE 8081
CMD ["python", "app.py"]