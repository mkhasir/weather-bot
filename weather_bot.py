"""
Телеграм-бот: утренний прогноз погоды для Сиднея с советами по одежде.

Источник прогноза: Open-Meteo (бесплатно, без API-ключа).
Запускается через GitHub Actions по будним дням в 7:00 по Сиднею.

Секреты (GitHub → Settings → Secrets and variables → Actions):
  TELEGRAM_BOT_TOKEN — токен бота от @BotFather
  TELEGRAM_CHAT_ID   — ваш chat id
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

# ---------------- Настройки (можно менять) ----------------
CITY_NAME = "Сиднее"
LATITUDE = -33.8688          # Sydney CBD
LONGITUDE = 151.2093
TIMEZONE = "Australia/Sydney"

DAY_START, DAY_END = 7, 22   # часы, в которых ищем дождь (7:00–22:00)
WARM_FROM = 10               # "утро" — до 10:00, холод утром не учитываем
COLD_LIMIT = 19              # ниже +19 → одеться потеплее
HOT_LIMIT = 25               # выше +25 → жаркий день
RAIN_PROB = 50               # вероятность осадков, %, от которой считаем "будет дождь"
RAIN_MM = 0.3                # или ожидаемое количество осадков за час, мм
# -----------------------------------------------------------

SYD = ZoneInfo(TIMEZONE)
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн",
          "июл", "авг", "сен", "окт", "ноя", "дек"]


def fetch_forecast():
    params = {
        "latitude": LATITUDE,
        "longitude": LONGITUDE,
        "hourly": "temperature_2m,precipitation_probability,precipitation",
        "timezone": TIMEZONE,
        "forecast_days": 1,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as r:
        data = json.load(r)
    h = data["hourly"]
    hours = []
    for t, temp, prob, mm in zip(h["time"], h["temperature_2m"],
                                 h["precipitation_probability"], h["precipitation"]):
        hours.append({
            "hour": int(t[11:13]),
            "temp": temp,
            "prob": prob or 0,
            "mm": mm or 0.0,
        })
    return hours


def group_hours(hours):
    """[13, 14, 15, 18] → ['13:00–16:00', '18:00–19:00']"""
    if not hours:
        return []
    ranges, start, prev = [], hours[0], hours[0]
    for h in hours[1:]:
        if h != prev + 1:
            ranges.append((start, prev))
            start = h
        prev = h
    ranges.append((start, prev))
    return [f"{a:02d}:00–{b + 1:02d}:00" for a, b in ranges]


def fmt_t(t):
    t = round(t)
    return f"+{t}°" if t > 0 else f"{t}°"


def build_message(hours, today):
    day = [h for h in hours if DAY_START <= h["hour"] < DAY_END]
    t_min = min(h["temp"] for h in day)
    t_max = max(h["temp"] for h in day)

    lines = [
        f"🌤 <b>Погода в {CITY_NAME} на сегодня</b>, "
        f"{WEEKDAYS[today.weekday()]} {today.day} {MONTHS[today.month - 1]}",
        f"🌡 Днём от {fmt_t(t_min)} до {fmt_t(t_max)}",
        "",
    ]
    warnings = 0

    # Дождь
    rainy = [h for h in day if h["prob"] >= RAIN_PROB or h["mm"] >= RAIN_MM]
    if rainy:
        when = ", ".join(group_hours([h["hour"] for h in rainy]))
        max_prob = max(h["prob"] for h in rainy)
        lines.append(f"☔️ <b>Будет дождь</b>: {when} (вероятность до {max_prob}%). "
                     f"Возьми зонт!")
        warnings += 1

    # Холод (без утренних часов)
    daytime = [h for h in day if h["hour"] >= WARM_FROM]
    cold = [h for h in daytime if h["temp"] < COLD_LIMIT]
    if cold:
        when = ", ".join(group_hours([h["hour"] for h in cold]))
        coldest = min(h["temp"] for h in cold)
        lines.append(f"🧥 <b>Будет прохладно</b>: до {fmt_t(coldest)} ({when}). "
                     f"Оденься потеплее — возьми кофту или куртку.")
        warnings += 1

    # Жара
    hot = [h for h in day if h["temp"] > HOT_LIMIT]
    if hot:
        peak = max(hot, key=lambda h: h["temp"])
        when = ", ".join(group_hours([h["hour"] for h in hot]))
        lines.append(f"🔥 <b>День будет жаркий</b>: до {fmt_t(peak['temp'])} "
                     f"около {peak['hour']:02d}:00 (жарко {when}). "
                     f"Лёгкая одежда, вода и солнцезащитный крем.")
        warnings += 1

    if not warnings:
        lines.append("👕 Погода комфортная, без дождя — одевайся как обычно.")

    return "\n".join(lines)


def send_telegram(text):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    body = json.dumps({"chat_id": chat_id, "text": text,
                       "parse_mode": "HTML"}).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def is_right_time(now):
    """GitHub Actions работает по UTC, поэтому в workflow два расписания:
    одно для летнего времени Сиднея (UTC+11), другое для зимнего (UTC+10).
    Здесь оставляем только то, которое сейчас соответствует 7 утра."""
    schedule = os.getenv("TRIGGER_SCHEDULE", "")
    expected_offset = {"55 19 * * 0-4": 11, "55 20 * * 0-4": 10}
    if schedule not in expected_offset:      # ручной запуск — шлём всегда
        return True
    offset = now.utcoffset().total_seconds() / 3600
    return offset == expected_offset[schedule]


def main():
    now = datetime.now(SYD)
    if not is_right_time(now):
        print("Не то расписание для текущего сезона — пропускаю.")
        return
    text = build_message(fetch_forecast(), now)
    print(text)
    if "--dry-run" in sys.argv:
        return
    send_telegram(text)
    print("Отправлено ✅")


if __name__ == "__main__":
    main()
