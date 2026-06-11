# Playwright base image: Python + Chromium system deps + Node.js (needed for
# private-quiz token decoding) all preinstalled.
FROM mcr.microsoft.com/playwright/python:v1.52.0-noble

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    # Browsers in the base image are tied to its Playwright version; reinstall
    # to match whatever version pip resolved from requirements.txt.
    && playwright install chromium

COPY . .

# Hugging Face Spaces (and good practice generally) run the container as
# UID 1000 — the Playwright image ships `pwuser` with exactly that UID.
RUN chown -R pwuser:pwuser /app
USER pwuser

# Bind the dashboard on all interfaces so the platform's health checks /
# keep-alive pings can reach it. The port comes from $PORT (or DASHBOARD_PORT).
ENV HOME=/home/pwuser \
    DASHBOARD_HOST=0.0.0.0 \
    DASHBOARD_OPEN=false \
    PYTHONUNBUFFERED=1

EXPOSE 8080

CMD ["python", "bot.py"]
