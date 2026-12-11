# Railway / Render / Fly.io kabi xizmatlar uchun.
# Sozlamalar (.env dagi qiymatlar) xizmatning "Variables" bo'limiga kiritiladi.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py formatting.py tools.py media.py library.py ./
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
CMD ["python", "bot.py"]
