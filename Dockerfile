FROM node:24-slim AS website
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY manage.py ./
COPY payout_checker ./payout_checker
COPY data/dev ./data/dev
COPY --from=website /frontend/dist ./frontend/dist
RUN python -m compileall -q payout_checker && useradd --no-create-home app
USER app
CMD ["python", "manage.py", "serve", "--demo"]
