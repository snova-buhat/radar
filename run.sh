#!/usr/bin/env bash
# Самодостаточный запуск проекта: окружение, пересборка артефактов, проверки.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"

if [ ! -d .venv ]; then
  echo "[1/6] Создаю окружение"
  "$PYTHON" -m venv .venv
else
  echo "[1/6] Окружение уже есть"
fi

echo "[2/6] Зависимости"
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

if [ -f data/raw/2026-11-29/meta.json ]; then
  echo "[3/6] Пересборка из локальных снимков"
  .venv/bin/python -m radar.cli run --no-fetch
else
  echo "[3/6] Локальных снимков нет — загрузка из сети"
  .venv/bin/python -m radar.cli run
fi

echo "[4/6] Три отчёта: валидация, статистика, аудит"
.venv/bin/python -m radar.cli reports

echo "[5/6] Кейс РПЖ"
.venv/bin/python -m radar.cli prostate

echo "[6/6] Экономическая ось"
.venv/bin/python -m radar.cli economics

echo
echo "Готово. Артефакты в out/."
echo "Интерфейс:  .venv/bin/python -m uvicorn app.main:app --port 8000"
echo "Тесты:      .venv/bin/python -m pytest tests -q"
