# Image that executes approved test runners. It contains no JARVIS code, secrets or credentials.
#   docker build -t jarvis-sandbox ./sandbox
FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-pip tini \
  && pip3 install --break-system-packages --no-cache-dir pytest \
  && ln -s /usr/bin/python3 /usr/local/bin/python \
  && rm -rf /var/lib/apt/lists/* && mkdir /workspace
COPY server.py /srv/server.py
ENV PYTHONDONTWRITEBYTECODE=1 HOME=/tmp npm_config_cache=/tmp/.npm npm_config_update_notifier=false
WORKDIR /workspace
USER node
ENTRYPOINT ["tini", "--"]
# Default command: the sidecar used by docker compose. `docker run ... jarvis-sandbox python -m pytest` also works.
CMD ["python", "/srv/server.py"]
