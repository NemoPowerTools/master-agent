FROM python:3.12-slim

# Google Chrome (headed, on a virtual screen) and fonts for the agents' pages.
RUN apt-get update && apt-get install -y --no-install-recommends wget gnupg ca-certificates xvfb fonts-liberation fonts-noto-color-emoji \
 && wget -qO- https://dl.google.com/linux/linux_signing_key.pub | gpg --dearmor > /usr/share/keyrings/google.gpg \
 && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/google.gpg] http://dl.google.com/linux/chrome/deb/ stable main" > /etc/apt/sources.list.d/google.list \
 && apt-get update && apt-get install -y --no-install-recommends google-chrome-stable \
 && rm -rf /var/lib/apt/lists/*

RUN useradd -m agent && mkdir /data && chown agent /data
WORKDIR /app
COPY pyproject.toml README.md ./
COPY masteragent ./masteragent
RUN pip install --no-cache-dir ".[anthropic,gemini]"

USER agent
ENV MASTERAGENT_HOME=/data MASTERAGENT_HOST=0.0.0.0 MASTERAGENT_PORT=8080 CHROME_PATH=/usr/bin/google-chrome MASTERAGENT_NO_SANDBOX=1
VOLUME /data
EXPOSE 8080
CMD ["masteragent", "serve"]
