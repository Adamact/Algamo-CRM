"""The deploy/ templates render, and keep the sandbox, limits and headers #12 requires.

Rendering mimics `envsubst "$VARS"` in deploy/provision.sh: only the listed `${NAME}`
variables are replaced, so nginx's own `$uri`, `$host` … stay.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
ROOT = DEPLOY.parent

VALUES = {
    "crm": {
        "INSTANCE": "crm",
        "INSTANCE_ID": "crm",
        "HOST": "crm.algamo.se",
        "PORT": "8100",
        "API_MEMORY_MAX": "768M",
        "WORKER_MEMORY_MAX": "512M",
    },
    "crm-staging": {
        "INSTANCE": "crm-staging",
        "INSTANCE_ID": "crm_staging",
        "HOST": "crm-staging.algamo.se",
        "PORT": "8101",
        "API_MEMORY_MAX": "384M",
        "WORKER_MEMORY_MAX": "256M",
    },
}

SANDBOX = (
    "NoNewPrivileges=yes",
    "ProtectSystem=strict",
    "ProtectHome=yes",
    "PrivateTmp=yes",
    "PrivateDevices=yes",
    "ProtectKernelTunables=yes",
    "ProtectKernelModules=yes",
    "ProtectKernelLogs=yes",
    "ProtectControlGroups=yes",
    "ProtectClock=yes",
    "ProtectHostname=yes",
    "RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX",
    "RestrictNamespaces=yes",
    "RestrictRealtime=yes",
    "RestrictSUIDSGID=yes",
    "LockPersonality=yes",
    "SystemCallArchitectures=native",
    "SystemCallFilter=@system-service",
    "CapabilityBoundingSet=",
    "UMask=0077",
)


def _provision_vars() -> set[str]:
    text = (DEPLOY / "provision.sh").read_text(encoding="utf-8")
    match = re.search(r"^VARS='([^']*)'", text, re.MULTILINE)
    assert match, "provision.sh defines VARS for envsubst"
    return set(re.findall(r"\$\{(\w+)\}", match.group(1)))


def render(name: str, instance: str = "crm") -> str:
    text = (DEPLOY / name).read_text(encoding="utf-8")
    allowed = _provision_vars()
    values = VALUES[instance]
    return re.sub(
        r"\$\{(\w+)\}", lambda m: values[m.group(1)] if m.group(1) in allowed else m.group(0), text
    )


def _directives(unit: str) -> set[str]:
    return {line.strip() for line in unit.splitlines() if line.strip() and line[0] != "#"}


@pytest.mark.parametrize(
    "template",
    [
        "systemd/crm-api.service.tmpl",
        "systemd/crm-worker.service.tmpl",
        "nginx/crm.algamo.se.conf.tmpl",
        "sudoers/crm-deploy.tmpl",
    ],
)
@pytest.mark.parametrize("instance", ["crm", "crm-staging"])
def test_templates_use_only_provisioned_variables(template: str, instance: str) -> None:
    used = set(re.findall(r"\$\{(\w+)\}", (DEPLOY / template).read_text(encoding="utf-8")))
    assert used <= _provision_vars()
    assert "${" not in render(template, instance)


@pytest.mark.parametrize(
    "unit", ["systemd/crm-api.service.tmpl", "systemd/crm-worker.service.tmpl"]
)
def test_units_are_sandboxed_and_limited(unit: str) -> None:
    directives = _directives(render(unit))
    for line in SANDBOX:
        assert line in directives, line
    assert "User=crm" in directives and "Group=crm" in directives
    assert "EnvironmentFile=/etc/crm/crm.env" in directives
    assert "ReadWritePaths=/var/lib/crm" in directives
    assert "Restart=on-failure" in directives and "RestartSec=5" in directives
    assert any(d.startswith("MemoryMax=") for d in directives)
    assert any(d.startswith("CPUQuota=") for d in directives)
    assert any(d.startswith("TimeoutStopSec=") for d in directives)


def test_api_limits_and_localhost_binding() -> None:
    unit = render("systemd/crm-api.service.tmpl")
    directives = _directives(unit)
    assert {"MemoryMax=768M", "CPUQuota=100%", "TasksMax=256", "TimeoutStopSec=30"} <= directives
    exec_start = " ".join(unit.split("ExecStart=")[1].split("\n")[:3]).replace("\\", " ")
    assert "--host 127.0.0.1 --port 8100" in exec_start
    assert "--forwarded-allow-ips=127.0.0.1" in exec_start
    assert "--no-access-log" in exec_start
    assert "--factory" in exec_start


def test_worker_limits() -> None:
    directives = _directives(render("systemd/crm-worker.service.tmpl"))
    assert {"MemoryMax=512M", "CPUQuota=50%"} <= directives
    assert "ExecStart=/var/www/crm/app/.venv/bin/crm worker" in directives


def test_staging_has_lower_limits() -> None:
    assert "MemoryMax=384M" in _directives(render("systemd/crm-api.service.tmpl", "crm-staging"))


HEADERS = (DEPLOY / "nginx/snippets/crm-security-headers.conf").read_text(encoding="utf-8")
HTTP_CONF = (DEPLOY / "nginx/conf.d/crm-http.conf").read_text(encoding="utf-8")
HEADERS_INCLUDE = "include /etc/nginx/snippets/crm-security-headers.conf;"


def _code(text: str) -> str:
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    return "\n".join(lines)


def test_security_headers_snippet() -> None:
    code = _code(HEADERS)
    for header in (
        'Strict-Transport-Security "max-age=63072000; includeSubDomains"',
        'X-Content-Type-Options "nosniff"',
        'X-Frame-Options "DENY"',
        'Referrer-Policy "strict-origin-when-cross-origin"',
        'Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=()"',
        'Cross-Origin-Opener-Policy "same-origin"',
        'Cross-Origin-Resource-Policy "same-origin"',
        'X-Robots-Tag "noindex, nofollow"',
        "Content-Security-Policy \"default-src 'self'; frame-ancestors 'none'",
        "Content-Security-Policy-Report-Only \"default-src 'self'; script-src 'self';",
    ):
        assert f"add_header {header}" in code, header
    assert "preload" not in code
    for line in code.splitlines():
        if "add_header" in line:
            assert line.rstrip().endswith("always;"), line
    strict = code.split("Content-Security-Policy-Report-Only", 1)[1]
    for directive in ("base-uri 'none'", "object-src 'none'", "report-uri /api/csp-report"):
        assert directive in strict
    assert "unsafe-inline" not in code and "unsafe-eval" not in code


def test_nginx_tls_proxy_limits_and_static_files() -> None:
    conf = render("nginx/crm.algamo.se.conf.tmpl")
    for line in (
        "ssl_protocols TLSv1.2 TLSv1.3;",
        "ssl_session_tickets off;",
        "server_tokens off;",
        "client_max_body_size 1m;",
        "client_max_body_size 25m;",
        "proxy_read_timeout 60s;",
        "proxy_read_timeout 300s;",
        "proxy_pass http://127.0.0.1:8100;",
        "proxy_set_header X-Request-ID $request_id;",
        "root /var/www/crm/app/frontend/dist;",
        "try_files $uri /index.html;",
        "return 301 https://$host$request_uri;",
        "ssl_certificate /etc/letsencrypt/live/crm.algamo.se/fullchain.pem;",
        'add_header Cache-Control "public, max-age=31536000, immutable" always;',
        'add_header Cache-Control "no-cache" always;',
        "limit_req zone=crm_login burst=20 nodelay;",
        "limit_req zone=crm_oauth burst=20 nodelay;",
        "limit_req zone=crm_csp burst=20 nodelay;",
        "limit_req zone=crm_health burst=30 nodelay;",
        "limit_req zone=crm_graph burst=200 nodelay;",
        r"location ~ /\. {",
        r"location ~ \.map$ {",
    ):
        assert line in conf, line
    assert "options-ssl-nginx.conf" not in _code(conf)
    # The installable app (#133): worker and manifest revalidated on every load.
    for path in ("/sw.js", "/manifest.webmanifest"):
        block = conf.split(f"location = {path} {{", 1)[1].split("}", 1)[0]
        assert 'add_header Cache-Control "no-cache" always;' in block, path
        assert "try_files $uri =404;" in block, path
    # 25m only on the import upload location, 300 s only on export locations.
    imports = conf.split("location /api/imports/", 1)[1].split("}", 1)[0]
    assert "client_max_body_size 25m;" in imports
    assert conf.count("client_max_body_size 25m;") == 1
    # Graph change notifications (#84): 1 MB and a 5 s read timeout on that location only.
    graph = conf.split("location /api/webhooks/graph/", 1)[1].split("}", 1)[0]
    assert "client_max_body_size 1m;" in graph and "proxy_read_timeout 5s;" in graph
    assert conf.count("proxy_read_timeout 5s;") == 1
    for zone in ("crm_login", "crm_oauth", "crm_invite", "crm_csp", "crm_health", "crm_graph"):
        assert f"zone={zone}:" in HTTP_CONF


def test_nginx_never_logs_query_strings() -> None:
    log_format = HTTP_CONF.split("log_format crm_redacted", 1)[1].split(";", 1)[0]
    assert "$uri" in log_format and "$request_id" in log_format
    for leaky in ("$request ", "$request_uri", "$args", "$query_string", "$http_referer",
                  "$http_cookie", "$http_authorization", '$request"'):  # fmt: skip
        assert leaky not in log_format
    conf = render("nginx/crm.algamo.se.conf.tmpl")
    access_logs = re.findall(r"access_log\s+\S+\s+(\S+);", conf)
    assert access_logs and set(access_logs) == {"crm_redacted"}
    assert "/var/log/crm-nginx/crm.error.log error;" in conf


def test_every_location_with_add_header_includes_the_security_headers() -> None:
    # nginx drops inherited add_header directives in a location that sets its own.
    conf = render("nginx/crm.algamo.se.conf.tmpl")
    tls_server_level = conf.split("# BEGIN TLS", 1)[1].split("location", 1)[0]
    assert HEADERS_INCLUDE in tls_server_level
    for block in re.findall(r"location[^{]*\{([^}]*)\}", conf):
        if "add_header" in block:
            assert HEADERS_INCLUDE in block, block


def test_nginx_http_only_bootstrap_without_certificate() -> None:
    conf = render("nginx/crm.algamo.se.conf.tmpl")
    bootstrap = re.sub(r"(?ms)^# BEGIN TLS$.*?^# END TLS$\n?", "", conf)
    assert "ssl_certificate" not in bootstrap and "listen 443" not in bootstrap
    assert "/.well-known/acme-challenge/" in bootstrap
    assert bootstrap.count("{") == bootstrap.count("}")


def test_sudoers_allows_only_its_own_units() -> None:
    rules = [
        line for line in render("sudoers/crm-deploy.tmpl").splitlines() if line[:1] not in ("#", "")
    ]
    assert rules
    for rule in rules:
        assert rule.startswith("crm ALL=(root) NOPASSWD: /usr/bin/systemctl ")
        command = rule.split("NOPASSWD: ")[1].split()
        assert command[1] in ("restart", "status")
        assert set(command[2:]) <= {"crm-api", "crm-worker"}


def test_deploy_script_calls_match_sudoers() -> None:
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    allowed = {
        line.split("NOPASSWD: ")[1].replace("${INSTANCE}", "$INSTANCE")
        for line in (DEPLOY / "sudoers/crm-deploy.tmpl").read_text(encoding="utf-8").splitlines()
        if "NOPASSWD" in line
    }
    for call in re.findall(r"sudo (/usr/bin/systemctl [^|\n]+)", script):
        normalized = call.replace('"', "").strip()
        assert normalized in allowed, normalized


def test_create_db_sql_is_safe() -> None:
    sql = (DEPLOY / "postgres/create_db.sql").read_text(encoding="utf-8")
    for role in ("crm_owner", "crm_app"):
        assert f"CREATE ROLE {role} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE" in sql
        assert f"\\password {role}" in sql
    assert "REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC" in sql
    assert not re.search(r"PASSWORD\s+'", sql, re.IGNORECASE), "no password literals"


def test_pg_hba_keeps_the_crm_roles_on_their_database() -> None:
    lines = [
        line.split()
        for line in (DEPLOY / "postgres/pg_hba.snippet").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    roles = "crm_owner,crm_app,crm_backup,crm_readonly"
    assert ["host", "crm", roles, "127.0.0.1/32", "scram-sha-256"] in lines
    assert ["host", "all", roles, "all", "reject"] in lines
    assert all(line[-1] in ("scram-sha-256", "reject") for line in lines)


def test_redis_acl_is_limited_to_crm_keys() -> None:
    acl = next(
        line
        for line in (DEPLOY / "redis/acl.snippet").read_text(encoding="utf-8").splitlines()
        if line.startswith("user crm ")
    )
    assert "~crm:*" in acl.split() and "-@dangerous" in acl.split()
    assert "~*" not in acl.split() and "allkeys" not in acl


def test_robots_txt_disallows_everything() -> None:
    robots = (ROOT / "frontend/public/robots.txt").read_text(encoding="utf-8")
    assert "User-agent: *" in robots and "Disallow: /" in robots


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")
@pytest.mark.parametrize(
    "script",
    ["provision.sh", "deploy.sh", "crm-cli.sh", "backup/crm-backup.sh", "backup/crm-restore.sh"],
)
def test_scripts_parse(script: str) -> None:
    result = subprocess.run(  # noqa: S603
        [shutil.which("bash") or "bash", "-n", str(DEPLOY / script)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_backup_unit_is_sandboxed_limited_and_low_priority() -> None:
    directives = _directives(render("systemd/crm-backup.service.tmpl"))
    for line in SANDBOX:
        assert line in directives, line
    assert {
        "Type=oneshot",
        "User=crm-backup",
        "EnvironmentFile=/etc/crm/backup.env",
        "MemoryMax=256M",
        "CPUQuota=25%",
        "Nice=10",
        "IOSchedulingClass=idle",
        "ReadWritePaths=/var/lib/crm-backup",
    } <= directives


def test_backup_script_prunes_by_age_uploads_the_journal_and_pings_last() -> None:
    script = (DEPLOY / "backup/crm-backup.sh").read_text(encoding="utf-8")
    assert '--max-age-days "$KEEP_DAYS"' in script and '"${KEEP_DAYS:=30}"' in script
    assert "--daily" not in script and "--monthly" not in script
    # The journal is encrypted to the same recipient before it leaves the server.
    journal = script[script.index("# 5. The GDPR erasure journal") : script.index("# 6. Status")]
    assert 'age --encrypt --recipient "$AGE_RECIPIENT"' in journal
    assert "$STORAGE_BOX_DIR/journal" in journal and "-rm" not in journal
    # The heartbeat is the last step, so only a complete run pings.
    assert script.rstrip().endswith("fi")
    assert script.index('"$BACKUP_HEARTBEAT_URL" ||') > script.index("install -m 0644")


def test_backup_timer_runs_twice_a_day_in_stockholm_time() -> None:
    directives = _directives((DEPLOY / "systemd/crm-backup.timer").read_text(encoding="utf-8"))
    assert {
        "OnCalendar=*-*-* 02:30,14:30 Europe/Stockholm",
        "Persistent=true",
        "RandomizedDelaySec=10m",
    } <= directives


def test_backup_role_bypasses_rls_but_reads_only_the_crm_database() -> None:
    sql = (DEPLOY / "postgres/create_backup_role.sql").read_text(encoding="utf-8")
    assert "CREATE ROLE crm_backup LOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE" in sql
    assert "default_transaction_read_only = on" in sql
    assert "pg_read_all_data" not in sql.split("--")[0] and "GRANT pg_read_all_data" not in sql
    assert not re.search(r"PASSWORD\s+'", sql, re.IGNORECASE)


def test_backup_never_writes_a_plaintext_dump() -> None:
    script = (DEPLOY / "backup/crm-backup.sh").read_text(encoding="utf-8")
    dump = re.search(r"^pg_dump .*?\n(.*)$", script, re.MULTILINE)
    assert dump and dump.group(1).strip().startswith("| age --encrypt")
    assert "set -euo pipefail" in script


# --- #106: shared slice, journal namespace, extra hardening ---------------------------


@pytest.mark.parametrize(
    "unit",
    [
        "systemd/crm-api.service.tmpl",
        "systemd/crm-worker.service.tmpl",
        "systemd/crm-backup.service.tmpl",
        "systemd/crm-hostcheck.service.tmpl",
    ],
)
def test_every_unit_runs_in_the_crm_slice_and_namespace(unit: str) -> None:
    directives = _directives(render(unit))
    assert {"Slice=crm.slice", "LogNamespace=crm"} <= directives


@pytest.mark.parametrize(
    "unit", ["systemd/crm-api.service.tmpl", "systemd/crm-worker.service.tmpl"]
)
def test_long_running_units_have_the_extra_hardening(unit: str) -> None:
    text = render(unit)
    directives = _directives(text)
    assert {"MemoryDenyWriteExecute=yes", "LimitNOFILE=4096"} <= directives
    unit_section = text.split("[Service]", 1)[0]
    assert "StartLimitIntervalSec=300" in unit_section and "StartLimitBurst=5" in unit_section


def test_the_crm_slice_caps_the_whole_crm() -> None:
    directives = _directives((DEPLOY / "systemd/crm.slice").read_text(encoding="utf-8"))
    assert {"MemoryHigh=1024M", "MemoryMax=1280M", "CPUQuota=150%", "TasksMax=512"} <= directives


def test_the_crm_journal_keeps_30_days() -> None:
    directives = _directives((DEPLOY / "systemd/journald@crm.conf").read_text(encoding="utf-8"))
    assert {"MaxRetentionSec=30day", "SystemMaxUse=1G"} <= directives


def test_local_dropin_example_has_no_real_paths() -> None:
    text = (DEPLOY / "systemd/local.conf.example").read_text(encoding="utf-8")
    assert "InaccessiblePaths=-/path/to/the/other/app" in text


# --- #105: host check -------------------------------------------------------------------


def test_the_host_check_runs_sandboxed_as_crm_every_ten_minutes() -> None:
    directives = _directives(render("systemd/crm-hostcheck.service.tmpl"))
    assert {"User=crm", "Type=oneshot", "ProtectSystem=strict", "NoNewPrivileges=yes"} <= directives
    assert "ExecStart=/var/www/crm/app/deploy/monitoring/hostcheck.sh" in directives
    timer = _directives((DEPLOY / "systemd/crm-hostcheck.timer").read_text(encoding="utf-8"))
    assert "OnUnitActiveSec=10min" in timer


def test_the_host_check_pings_only_when_everything_is_fine() -> None:
    script = (DEPLOY / "monitoring/hostcheck.sh").read_text(encoding="utf-8")
    exit_at = script.index("exit 1")
    assert script.index("curl") > exit_at  # the ping comes after the failure exit
    assert "DISK_MAX_PERCENT:-85" in script and "crm-api crm-worker" in script
