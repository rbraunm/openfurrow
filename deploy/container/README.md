# OpenFurrow in containers

One server for a department: the web server, the scheduler, PostgreSQL, and Caddy in front for
HTTPS. Needs Docker Engine with Compose 2.24 or newer. In a folder of its own, with
`compose.yaml` and `Caddyfile` from this one:

```bash
echo "OPENFURROW_HOST=trials.example.edu" > .env                       # the name people open
(umask 077; openssl rand -hex 24 > storePassword); sudo chown 10001 storePassword
docker compose up --detach
docker compose run --rm web setup --administrator ana                  # asks for a password
```

Then open `https://trials.example.edu` and sign in: everything else is under Administration.

- **Certificates.** Caddy gets them from Let's Encrypt, for which ports 80 and 443 must be reachable
  from the internet. Inside a campus, use your own: put them in the folder, mount them, and set
  `OPENFURROW_TLS=tls /certificates/server.pem /certificates/server.key` in `.env`;
  `OPENFURROW_TLS=tls internal` makes a certificate of its own for a trial run.
- **Your own proxy** instead of Caddy: remove the `https` service, publish port 8420 of `web` to the proxy,
  and name the proxy's network in `OPENFURROW_TRUSTED_PROXIES`.
- **Backups.** The scheduler makes one every night in the volume `backups` and keeps the newest fourteen.
  Copy that volume to another machine. One now: `docker compose exec web python -P -m openfurrow.osService.container backup @store --folder /backups`.
- **A newer version:** `docker compose pull && docker compose up --detach`. The web server backs the store up
  and upgrades it before it serves; the scheduler waits for that. There is no way back but the backup.
- **State:** `docker compose ps`, `docker compose logs`, and `https://<host>/ready` for a monitor. The logs name
  routes and outcomes, never a person or an address.
- **Any command** of `openfurrow` runs in the container, `@store` standing for its store:
  `docker compose run --rm web account list @store`.
- **Settings** of the config file (limits, threads) come from `/etc/openfurrow/openfurrow.yaml` if you mount one.

Without PostgreSQL and HTTPS, for one machine:

```bash
docker run --rm -it -v openfurrow:/data ghcr.io/rbraunm/openfurrow setup --administrator ana
docker run --detach -v openfurrow:/data -v openfurrowBackups:/backups -p 127.0.0.1:8420:8420 ghcr.io/rbraunm/openfurrow
```

The containers run without root, without capabilities and with a read-only file system. To build the image:
`docker build --file deploy/container/Dockerfile --tag openfurrow .`; `scripts/containerSmoke.py` builds and tries it.
