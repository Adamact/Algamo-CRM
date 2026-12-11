# Isolation from the co-hosted app

The CRM shares one Hetzner server with another production app: the kernel, host nginx, the Postgres 16 cluster and Redis. Two things must hold: a bug or compromise in the CRM cannot reach the other app's data (and the reverse), and the CRM cannot starve the other app of memory, CPU, connections or disk (#12, #106). Organization isolation inside the CRM (R3) is [multi-tenancy.md](../architecture/multi-tenancy.md).

Run `crm ops-check-isolation` on the server after every change here (`sudo -u crm /var/www/crm/app/deploy/crm-cli.sh crm ops-check-isolation`): it uses the app's own credentials and prints one OK/FAIL line per check. Its Redis checks only queue `FLUSHALL` inside `MULTI` and always discard it, so they never flush anything.

## Layers

| Layer | What holds | Verify |
|:--|:--|:--|
| OS user | `crm` is a system user with `/usr/sbin/nologin`; sudo only for restarting/inspecting its own two units; not in `adm`, `www-data` or the other app's group | `getent passwd crm`; `id crm`; `sudo -l -U crm` |
| Files | `/etc/crm/crm.env` `0640 root:crm`; `/var/lib/crm` `0750 crm:crm`; `/var/www/crm` `0751`; the checkout is read-only to the running services (`ProtectSystem=strict`); the other app's directories are hidden from the CRM units (`InaccessiblePaths=` drop-in, `deploy/systemd/local.conf.example`) and the other app's users cannot read CRM directories | `stat -c '%a %U:%G %n' /etc/crm/crm.env /var/lib/crm /var/www/crm`; `sudo -u <other app user> ls /var/lib/crm` fails |
| Database | Own database `crm`; `REVOKE CONNECT ... FROM PUBLIC` on it; the other app's databases must also not grant `CONNECT` to `PUBLIC` | `sudo -u postgres psql -c '\l'` (no `=c/` for PUBLIC on any database) |
| Roles | `crm_app` (runtime): no superuser, no BYPASSRLS, owns nothing, no `DELETE`, cannot change `audit_log`/`record_events`; `crm_owner` (migrations only); `crm_readonly` (support, RLS applies, read-only); `crm_backup` (BYPASSRLS, read-only, explicit grants, never `pg_read_all_data`). All from `deploy/postgres/create_db.sql`, `create_backup_role.sql`, `hardening.sql` | `crm ops-check-isolation`; `tests/integration/test_db_privileges.py` in CI |
| Connection limits | `crm_owner` 5, `crm_app` 30, `crm_readonly` 3, `crm_backup` 2; API pool 8, worker pool 4 (`DATABASE_POOL_MAX_SIZE`) | `sudo -u postgres psql -c "select rolname, rolconnlimit from pg_roles where rolname like 'crm%'"` |
| Timeouts | `crm_app`: `statement_timeout 15s`, `idle_in_transaction_session_timeout 30s`, `lock_timeout 5s` (long GDPR jobs raise them with `SET LOCAL`) | `crm ops-check-isolation`; `\drds` in psql |
| pg_hba | CRM roles only to the `crm` database, only over localhost, scram; no other role to `crm` | `deploy/postgres/pg_hba.snippet`; `psql "postgresql://crm_app:…@127.0.0.1/<other db>"` is rejected |
| Redis | ACL user `crm`: `+@all -@admin -@dangerous +info`, keys `~crm:*` only (no `FLUSHALL`, `CONFIG`, `KEYS`, `DEBUG`, `SHUTDOWN`) | `crm ops-check-isolation`; the worker still processes jobs; `redis-cli --user crm --pass … SET other:key 1` → `NOPERM` |
| Secrets | Own env files and secrets, never shared with the other app ([secrets.md](../secrets.md#inventory)) | `ls -l /etc/crm/` |
| Journal | Own namespace `LogNamespace=crm`, 30 days / 1 GB (`/etc/systemd/journald@crm.conf`) | `journalctl --namespace=crm -u crm-api -n 5`; `systemctl status systemd-journald@crm` |
| Resource limits | Per unit (API 768M / 100 % CPU, worker 512M / 50 %, backup 256M / 25 %) and for the CRM as a whole in `crm.slice` (`MemoryHigh=1024M`, `MemoryMax=1280M`, `CPUQuota=150%`, `TasksMax=512`); `LimitNOFILE=4096`; crash-loop guard (5 starts in 5 min) | `systemctl show crm.slice -p MemoryHigh,MemoryMax,CPUQuotaPerSecUSec,TasksMax`; `systemd-cgls /crm.slice` |
| Sandbox | The systemd sandbox from #12 plus `MemoryDenyWriteExecute=yes` | `systemd-analyze security crm-api.service` and `crm-worker.service`: target exposure **3.0 or lower** (record the scores below) |
| nginx | Own server block and `crm`-prefixed includes; never the global `nginx.conf` or another site's file ([nginx.md](nginx.md)) | `nginx -T \| grep -n crm` |
| TLS certificate | Own certificate for `crm.algamo.se` (certbot) | `certbot certificates` |

The optional staging instance has its own user, cluster, sibling slice `crm_staging.slice` (512M, 25 %) and journal namespace `crm-staging`, so it can starve neither production nor the co-hosted app: [environments.md](environments.md#resource-isolation).

## Sizing the slice

The slice limits must leave the other app its headroom. With `R` GB of RAM and `C` cores on the server, keep `MemoryMax` of `crm.slice` at or below about `R/3`, `MemoryHigh` about 80 % of that, and `CPUQuota` at or below `C × 50 %` (`150%` = 1.5 cores). If the server has less than 4 GB or fewer than 3 cores, lower the values in `deploy/systemd/crm.slice` before installing it. Check the effect with `systemd-cgtop`.

## Redis option B

Redis ACLs cannot stop a user from selecting another DB number, so keys are protected (`~crm:*`) but the server is shared. If the other app ever stores anything sensitive in Redis, run a separate `redis-server` for the CRM: unix socket owned by group `crm` (`unixsocketperm 770`), `port 0`, `maxmemory 128mb`, `maxmemory-policy noeviction` (jobs must never be evicted), and point `REDIS_URL` at `unix:///run/redis-crm/redis.sock`.

## Manual checks (record the date)

| Check | Result | Date |
|:--|:--|:--|
| `crm ops-check-isolation` all OK on the server | | |
| `systemd-analyze security crm-api.service` exposure | | |
| `systemd-analyze security crm-worker.service` exposure | | |
| `MemoryDenyWriteExecute=yes`: password login (argon2) and the worker still work | | |
| A memory hog in a test unit inside `crm.slice` is killed at the limit, other services unaffected: `systemd-run --slice=crm.slice -p MemoryMax=64M --wait python3 -c "x=bytearray(10**9)"` | | |
| `journalctl --namespace=crm` shows CRM logs | | |
| No database in the cluster grants `CONNECT` to PUBLIC | | |
