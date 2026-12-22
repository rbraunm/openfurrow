# SPDX-License-Identifier: Apache-2.0
# docker build --file deploy/container/Dockerfile --tag openfurrow .
FROM python:3.14-slim AS build
COPY . /source
RUN python -m pip wheel --quiet --no-deps --wheel-dir /wheels --constraint /source/constraints.txt /source

FROM python:3.14-slim
RUN apt-get update -q \
  && apt-get install -qy --no-install-recommends postgresql-common ca-certificates \
  && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
  && apt-get install -qy --no-install-recommends postgresql-client-18 \
  && apt-get purge -qy --auto-remove postgresql-common \
  && rm -rf /var/lib/apt/lists/* \
  && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin openfurrow \
  && install -d -o openfurrow -g openfurrow -m 0750 /data /backups
COPY --from=build /wheels /wheels
COPY constraints.txt /wheels/
RUN python -m pip install --quiet --root-user-action ignore --no-cache-dir --no-compile --constraint /wheels/constraints.txt \
    "$(ls /wheels/openfurrow-*.whl)[service,postgresql]" \
  && python -m compileall -q /usr/local/lib/python3.14/site-packages \
  && rm -rf /wheels
ENV OPENFURROW_STORE=/data/openfurrow.db OPENFURROW_BACKUPS=/backups PYTHONUNBUFFERED=1
VOLUME ["/data", "/backups"]
EXPOSE 8420
USER openfurrow
WORKDIR /data
ENTRYPOINT ["python", "-P", "-m", "openfurrow.osService.container"]
CMD ["web"]
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s CMD ["python", "-P", "-m", "openfurrow.osService.container", "healthy"]
LABEL org.opencontainers.image.title="OpenFurrow" \
  org.opencontainers.image.description="Reproducible agricultural trial management" \
  org.opencontainers.image.licenses="Apache-2.0" \
  org.opencontainers.image.source="https://github.com/rbraunm/openfurrow"
