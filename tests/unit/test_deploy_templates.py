"""The deploy/ templates render, and keep the sandbox, limits and headers #12 requires.

Rendering mimics `envsubst "$VARS"` in deploy/provision.sh: only the listed `${NAME}`
variables are replaced, so nginx's own `$uri`, `$host` … stay. The nginx site also loses
its STAGING_BASIC_AUTH blocks unless provision.sh turns basic auth on (staging, #104).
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


SITE = "nginx/crm.algamo.se.conf.tmpl"
# The same range as provision.sh's sed (checked in test_provision_strips_basic_auth_...).
BASIC_AUTH_SED = (
    "sed -i '/^[[:space:]]*# BEGIN STAGING_BASIC_AUTH$/,"
    '/^[[:space:]]*# END STAGING_BASIC_AUTH$/d\' "$tmp/nginx"'
)
BASIC_AUTH_BLOCK = re.compile(
    r"(?m)^[ \t]*# BEGIN STAGING_BASIC_AUTH\n(?:.*\n)*?[ \t]*# END STAGING_BASIC_AUTH\n"
)


def _basic_auth_on(instance: str) -> bool:
    """STAGING_BASIC_AUTH as provision.sh sets it in the instance's `case` branch."""
    text = (DEPLOY / "provision.sh").read_text(encoding="utf-8")
    branch = re.search(rf"^  {re.escape(instance)}\)\n(.*?)^    ;;", text, re.M | re.S)
    assert branch, instance
    [value] = re.findall(r"^\s*STAGING_BASIC_AUTH=(\d)$", branch.group(1), re.M)
    return value == "1"


def render(name: str, instance: str = "crm") -> str:
    text = (DEPLOY / name).read_text(encoding="utf-8")
    allowed = _provision_vars()
    values = VALUES[instance]
    text = re.sub(
        r"\$\{(\w+)\}", lambda m: values[m.group(1)] if m.group(1) in allowed else m.group(0), text
    )
    if name == SITE and not _basic_auth_on(instance):
        text = BASIC_AUTH_BLOCK.sub("", text)
    return text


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
        "limit_req zone=crm_inbound burst=60 nodelay;",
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
    # The quote's PDF (#122): 11 MB on the org-scoped upload route only, a regex location
    # (prefix locations like /api/imports/ never see /api/o/<slug>/...).
    pdf = conf.split("location ~ ^/api/o/[^/]+/quotes/[^/]+/attachments$ {", 1)[1]
    pdf = pdf.split("}", 1)[0]
    assert "client_max_body_size 11m;" in pdf
    assert conf.count("client_max_body_size 11m;") == 1
    # Graph change notifications (#84): 1 MB and a 5 s read timeout on that location only.
    graph = conf.split("location /api/webhooks/graph/", 1)[1].split("}", 1)[0]
    assert "client_max_body_size 1m;" in graph and "proxy_read_timeout 5s;" in graph
    assert conf.count("proxy_read_timeout 5s;") == 1
    # Website forms (#123): 16 KB, like the app's own cap, on that location only.
    inbound = conf.split("location /api/inbound/forms/", 1)[1].split("}", 1)[0]
    assert "client_max_body_size 16k;" in inbound and "proxy_read_timeout 10s;" in inbound
    assert conf.count("client_max_body_size 16k;") == 2  # and /api/csp-report
    # Newsletter signups (#143): 8 KB, like the app's own cap.
    signup = conf.split("location /api/public/newsletter/signup/", 1)[1].split("}", 1)[0]
    assert "client_max_body_size 8k;" in signup and "limit_req zone=crm_inbound" in signup
    zones = ("crm_login", "crm_oauth", "crm_invite", "crm_csp", "crm_health", "crm_graph")
    for zone in (*zones, "crm_inbound"):
        assert f"zone={zone}:" in HTTP_CONF


def test_nginx_never_logs_query_strings() -> None:
    log_format = HTTP_CONF.split("log_format crm_redacted", 1)[1].split(";", 1)[0]
    assert "$crm_log_uri" in log_format and "$request_id" in log_format
    # $crm_log_uri is $uri (no query string) with invite and reset tokens replaced by "-".
    log_uri_map = HTTP_CONF.split("map $uri $crm_log_uri {", 1)[1].split("}", 1)[0]
    assert re.search(r"default\s+\$uri;", log_uri_map)
    for route in ("/invite/", "/reset-password/", "/api/invitations/", "/api/auth/password-reset/"):
        assert f"{route}-$1;" in log_uri_map, route
    for leaky in ("$request ", "$request_uri", "$args", "$query_string", "$http_referer",
                  "$http_cookie", "$http_authorization", '$request"'):  # fmt: skip
        assert leaky not in log_format
    conf = render("nginx/crm.algamo.se.conf.tmpl")
    access_logs = re.findall(r"access_log\s+\S+\s+(\S+);", conf)
    assert access_logs and set(access_logs) == {"crm_redacted"}
    assert "/var/log/crm-nginx/crm.error.log error;" in conf


@pytest.mark.parametrize("instance", ["crm", "crm-staging"])
def test_every_location_with_add_header_includes_the_security_headers(instance: str) -> None:
    # nginx drops inherited add_header directives in a location that sets its own.
    conf = render("nginx/crm.algamo.se.conf.tmpl", instance)
    tls_server_level = conf.split("# BEGIN TLS", 1)[1].split("location", 1)[0]
    assert HEADERS_INCLUDE in tls_server_level
    for block in re.findall(r"location[^{]*\{([^}]*)\}", conf):
        if "add_header" in block:
            assert HEADERS_INCLUDE in block, block


@pytest.mark.parametrize("instance", ["crm", "crm-staging"])
def test_nginx_http_only_bootstrap_without_certificate(instance: str) -> None:
    conf = render("nginx/crm.algamo.se.conf.tmpl", instance)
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
    [
        "provision.sh",
        "deploy.sh",
        "crm-cli.sh",
        "check_env_distinct.sh",
        "backup/crm-backup.sh",
        "backup/crm-restore.sh",
        "backup/install-tools.sh",
    ],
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
        # Root-owned, never the app checkout the crm user can write.
        "ExecStart=/usr/local/lib/crm-tools/crm-backup.sh",
    } <= directives


def test_the_restore_runs_nothing_from_the_app_checkout() -> None:
    """It runs as root and postgres and is handed the age key: its code, Python and
    modules come from the root-owned tools directory; the app's migrations are data."""
    script = (DEPLOY / "backup/crm-restore.sh").read_text(encoding="utf-8")
    assert ".venv" not in script.split("set -euo pipefail", 1)[1]
    assert '[[ $HERE == "$TOOLS" ]]' in script
    assert 'sudo -u postgres "$TOOLS/venv/bin/python" -I' in script
    assert "$APP_DIR/scripts" not in script and "from crm" not in script
    installer = (DEPLOY / "backup/install-tools.sh").read_text(encoding="utf-8")
    assert "--require-hashes --no-build" in installer
    assert "must be owned by root" in installer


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


def test_backup_fails_when_it_cannot_look_into_the_state_directory() -> None:
    """Without the ACLs from provision.sh the files and the journal read as missing; the
    run must fail then (after the dump is uploaded), not skip them."""
    script = (DEPLOY / "backup/crm-backup.sh").read_text(encoding="utf-8")
    guard = script.index("cannot look into")
    assert script.index("uploaded to $STORAGE_BOX_HOST") < guard < script.index("# 3b.")
    assert 'for dir in "$FILES_DIR" "$JOURNAL_DIR"' in script
    assert "[[ -d $parent && ! -x $parent ]]" in script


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


# --- #104: staging lock-down --------------------------------------------------------------


def _locations(conf: str) -> dict[str, str]:
    return {
        match.group(1).strip(): match.group(2)
        for match in re.finditer(r"location([^{]*)\{([^}]*)\}", conf)
    }


def test_provision_turns_basic_auth_on_for_staging_only() -> None:
    assert _basic_auth_on("crm-staging") and not _basic_auth_on("crm")
    script = (DEPLOY / "provision.sh").read_text(encoding="utf-8")
    assert BASIC_AUTH_SED in script
    # Stripped before the TLS part is handled, so both renderings agree.
    assert script.index(BASIC_AUTH_SED) < script.index("# BEGIN TLS$/,/^# END TLS$/d")


STAGING_GATE_INCLUDE = "include /etc/nginx/${INSTANCE}-gate.conf;"


def test_staging_sends_the_gate_to_the_app_and_production_does_not() -> None:
    staging, production = render(SITE, "crm-staging"), render(SITE, "crm")
    server_level = staging.split("# BEGIN TLS", 1)[1].split("location", 1)[0]
    assert "include /etc/nginx/crm-staging-gate.conf;" in server_level
    assert "gate.conf" not in _code(production)
    # Every location inherits it: none sets proxy headers of its own.
    tls_code = _code(staging.split("# BEGIN TLS", 1)[1])
    first_location = re.search(r"(?m)^\s*location\b", tls_code)
    assert first_location and "proxy_set_header" not in tls_code[first_location.start() :]
    provision = (DEPLOY / "provision.sh").read_text(encoding="utf-8")
    assert "openssl rand -hex 32" in provision and "STAGING_GATE_SECRET=" in provision


def test_the_basic_auth_blocks_hold_only_basic_auth() -> None:
    # Removing them (production) changes nothing else: same config as before #104.
    template = (DEPLOY / SITE).read_text(encoding="utf-8")
    blocks = BASIC_AUTH_BLOCK.findall(template)
    assert len(blocks) == 2
    for block in blocks:
        code = [line.strip() for line in _code(block).splitlines() if line.strip()]
        # Basic auth, and the staging gate test login requires behind it (security review
        # 2026-12-12): nothing that could weaken production when the blocks are removed.
        assert code and all(
            line.startswith("auth_basic") or line == STAGING_GATE_INCLUDE for line in code
        ), code
    assert "auth_basic" not in _code(BASIC_AUTH_BLOCK.sub("", template))


def test_production_has_no_basic_auth() -> None:
    conf = render(SITE, "crm")
    assert "auth_basic" not in conf
    assert not re.search(r"(?m)^\s*# (BEGIN|END) STAGING_BASIC_AUTH$", conf)


def test_staging_requires_basic_auth_for_everything_but_health() -> None:
    conf = render(SITE, "crm-staging")
    http_part, tls_part = conf.split("# BEGIN TLS", 1)
    assert "auth_basic" not in _code(http_part)  # port 80: ACME and the redirect only
    server_level = tls_part.split("location", 1)[0]
    assert 'auth_basic "Algamo CRM staging";' in server_level
    assert "auth_basic_user_file /etc/nginx/crm-staging.htpasswd;" in server_level
    locations = _locations(tls_part)
    assert "auth_basic off;" in locations["= /api/health"]
    exempt = [name for name, body in locations.items() if "auth_basic" in body]
    assert exempt == ["= /api/health"]


HARDENING = (
    "include ",
    "add_header ",
    "limit_req ",
    "ssl_protocols ",
    "ssl_ciphers ",
    "ssl_session_tickets ",
    "server_tokens ",
    "client_max_body_size ",
    "proxy_read_timeout ",
    "location ",
    "return ",
)


def test_staging_keeps_production_hardening() -> None:
    # Same headers (X-Robots-Tag included), robots.txt, limits and log format as production.
    production, staging = render(SITE, "crm"), render(SITE, "crm-staging")

    def hardening(conf: str) -> list[str]:
        lines = (line.strip() for line in _code(conf).splitlines())
        gate = STAGING_GATE_INCLUDE.replace("${INSTANCE}", "crm-staging")
        return [line for line in lines if line.startswith(HARDENING) and line != gate]

    assert hardening(staging) == hardening(production)
    assert HEADERS_INCLUDE in staging.split("# BEGIN TLS", 1)[1].split("location", 1)[0]
    assert "location = /robots.txt" in staging


@pytest.mark.parametrize(
    ("instance", "slice_", "namespace"),
    [("crm", "crm.slice", "crm"), ("crm-staging", "crm_staging.slice", "crm-staging")],
)
@pytest.mark.parametrize(
    "unit", ["systemd/crm-api.service.tmpl", "systemd/crm-worker.service.tmpl"]
)
def test_each_instance_runs_in_its_own_slice_and_namespace(
    unit: str, instance: str, slice_: str, namespace: str
) -> None:
    directives = _directives(render(unit, instance))
    assert {f"Slice={slice_}", f"LogNamespace={namespace}", f"User={instance}"} <= directives
    # provision.sh installs both files for the instance.
    assert (DEPLOY / "systemd" / slice_).is_file()
    assert (DEPLOY / "systemd" / f"journald@{namespace}.conf").is_file()


def test_the_staging_slice_is_a_sibling_clearly_below_production() -> None:
    # A dash would nest it inside crm.slice and share production's ceiling.
    assert "-" not in "crm_staging.slice".removesuffix(".slice")
    staging = _directives((DEPLOY / "systemd/crm_staging.slice").read_text(encoding="utf-8"))
    assert {"MemoryMax=512M", "CPUQuota=25%"} <= staging
    production = _directives((DEPLOY / "systemd/crm.slice").read_text(encoding="utf-8"))
    assert "MemoryMax=1280M" in production and "CPUQuota=150%" in production
    journal = _directives(
        (DEPLOY / "systemd/journald@crm-staging.conf").read_text(encoding="utf-8")
    )
    assert {"MaxRetentionSec=14day", "SystemMaxUse=256M"} <= journal


def test_only_production_installs_the_host_check() -> None:
    # It runs as the crm user in crm.slice: never a staging unit.
    script = (DEPLOY / "provision.sh").read_text(encoding="utf-8")
    for line in script.splitlines():
        if "hostcheck" in line and not line.lstrip().startswith("#"):
            assert "$INSTANCE" not in line, line
    assert script.count("if [[ $INSTANCE == crm ]]; then") >= 2


def test_deploy_smokes_staging_after_health_and_headers() -> None:
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    smoke = script.index('python3 scripts/smoke.py --base-url "$base_url" "${auth_args[@]}"')
    assert smoke > script.index("/api/health") > 0
    assert smoke > script.index('python3 scripts/check_headers.py "$base_url" "${auth_args[@]}"')
    assert script.rfind("if [[ $INSTANCE == crm-staging ]]; then", 0, smoke) > 0
    # The credentials come from the env file, by variable name, before anything changes.
    read = script.index("STAGING_BASIC_AUTH=$(sed -n")
    assert read < script.index("git fetch")
    assert "auth_args=(--basic-auth-env STAGING_BASIC_AUTH)" in script


ENV_PROD = """\
APP_ENV=production
DATABASE_URL=postgresql://crm_app:fiktiv-app-a@127.0.0.1:5432/crm
MIGRATION_DATABASE_URL=postgresql://crm_owner:fiktiv-owner-a@127.0.0.1:5432/crm
REDIS_URL=redis://crm:fiktiv-redis-a@127.0.0.1:6379/0
SESSION_SECRET=fiktiv-session-a
TOKEN_ENCRYPTION_KEYS=fiktiv-key-1,fiktiv-key-2
GDPR_SUPPRESSION_KEY=fiktiv-gdpr-a
MICROSOFT_CLIENT_ID=fiktiv-id-a
MICROSOFT_CLIENT_SECRET="fiktiv-ms-a"
LOG_LEVEL=INFO
"""
ENV_STAGING = """\
APP_ENV=staging
DATABASE_URL=postgresql://crm_app:fiktiv-app-b@127.0.0.1:5433/crm_staging
MIGRATION_DATABASE_URL=postgresql://crm_owner:fiktiv-owner-b@127.0.0.1:5433/crm_staging
REDIS_URL=redis://crm_staging:fiktiv-redis-b@127.0.0.1:6379/1
SESSION_SECRET=fiktiv-session-b
TOKEN_ENCRYPTION_KEYS=fiktiv-key-3
GDPR_SUPPRESSION_KEY=fiktiv-gdpr-b
MICROSOFT_CLIENT_ID=fiktiv-id-b
MICROSOFT_CLIENT_SECRET=fiktiv-ms-b
LOG_LEVEL=INFO
ENABLE_TEST_LOGIN=true
STAGING_BASIC_AUTH=smoke-runner:fiktiv-basic
"""


def _check_env_distinct(tmp_path: Path, prod: str, staging: str) -> subprocess.CompletedProcess:
    (tmp_path / "crm.env").write_text(prod, encoding="utf-8", newline="\n")
    (tmp_path / "crm-staging.env").write_text(staging, encoding="utf-8", newline="\n")
    return subprocess.run(  # noqa: S603
        [
            shutil.which("bash") or "bash",
            str(DEPLOY / "check_env_distinct.sh"),
            (tmp_path / "crm.env").as_posix(),
            (tmp_path / "crm-staging.env").as_posix(),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _verdicts(stdout: str) -> dict[str, str]:
    return dict(
        line.strip().split(None, 1) for line in stdout.splitlines() if line.startswith("  ")
    )


def _assert_no_values_or_hashes(result: subprocess.CompletedProcess) -> None:
    output = result.stdout + result.stderr
    assert "fiktiv-" not in output
    assert not re.search(r"[0-9a-f]{16,}", output), "no fingerprint, not even a prefix"


needs_bash = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("sha256sum") is None,
    reason="bash and sha256sum not available",
)


@needs_bash
def test_check_env_distinct_reports_different_for_every_secret(tmp_path: Path) -> None:
    result = _check_env_distinct(tmp_path, ENV_PROD, ENV_STAGING)
    assert result.returncode == 0, result.stderr
    verdicts = _verdicts(result.stdout)
    for name in (
        "SESSION_SECRET",
        "TOKEN_ENCRYPTION_KEYS",
        "GDPR_SUPPRESSION_KEY",
        "MICROSOFT_CLIENT_SECRET",
        "MICROSOFT_CLIENT_ID",
        "DATABASE_URL:password",
        "MIGRATION_DATABASE_URL:password",
        "REDIS_URL:password",
    ):
        assert verdicts[name] == "different", name
    assert verdicts["LOG_LEVEL"] == "same"
    assert verdicts["STAGING_BASIC_AUTH"] == "only in staging"
    _assert_no_values_or_hashes(result)


@needs_bash
@pytest.mark.parametrize(
    ("old", "new", "name", "verdict"),
    [
        ("fiktiv-session-b", "fiktiv-session-a", "SESSION_SECRET", "same"),
        # The same password inside an otherwise different URL (other port and database).
        ("fiktiv-app-b", "fiktiv-app-a", "DATABASE_URL:password", "same"),
        ("fiktiv-redis-b", "fiktiv-redis-a", "REDIS_URL:password", "same"),
        # Quotes are stripped as systemd does.
        ("fiktiv-ms-b", '"fiktiv-ms-a"', "MICROSOFT_CLIENT_SECRET", "same"),
        # One old production key left in staging's keyring is a shared secret.
        ("fiktiv-key-3", "fiktiv-key-3, fiktiv-key-2", "TOKEN_ENCRYPTION_KEYS", "same (a key"),
    ],
)
def test_check_env_distinct_fails_on_a_shared_secret(
    tmp_path: Path, old: str, new: str, name: str, verdict: str
) -> None:
    result = _check_env_distinct(tmp_path, ENV_PROD, ENV_STAGING.replace(old, new))
    assert result.returncode == 1
    assert _verdicts(result.stdout)[name].startswith(verdict)
    assert "FAILED" in result.stderr
    _assert_no_values_or_hashes(result)


@needs_bash
def test_check_env_distinct_shows_unset_secrets_without_failing(tmp_path: Path) -> None:
    staging = ENV_STAGING.replace("GDPR_SUPPRESSION_KEY=fiktiv-gdpr-b", "GDPR_SUPPRESSION_KEY=")
    staging = staging.replace("MICROSOFT_CLIENT_SECRET=fiktiv-ms-b\n", "")
    result = _check_env_distinct(tmp_path, ENV_PROD, staging)
    assert result.returncode == 0, result.stderr
    verdicts = _verdicts(result.stdout)
    assert verdicts["GDPR_SUPPRESSION_KEY"] == "unset (empty in staging)"
    assert verdicts["MICROSOFT_CLIENT_SECRET"] == "only in production"  # noqa: S105


@needs_bash
def test_check_env_distinct_refuses_unreadable_or_identical_files(tmp_path: Path) -> None:
    (tmp_path / "crm.env").write_text(ENV_PROD, encoding="utf-8")
    script = str(DEPLOY / "check_env_distinct.sh")
    bash = shutil.which("bash") or "bash"
    missing = subprocess.run(  # noqa: S603
        [bash, script, (tmp_path / "crm.env").as_posix(), (tmp_path / "nope.env").as_posix()],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert missing.returncode == 2 and "cannot read" in missing.stderr
    same = subprocess.run(  # noqa: S603
        [bash, script, (tmp_path / "crm.env").as_posix(), (tmp_path / "crm.env").as_posix()],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert same.returncode == 2 and "same file" in same.stderr
