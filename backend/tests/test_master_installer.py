from __future__ import annotations

import json
import os
import socket
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MASTER = ROOT / 'install-tld.sh'
pytestmark = pytest.mark.skipif(os.name == 'nt', reason='Native Bash installer is tested in Linux Docker')


@pytest.fixture(autouse=True)
def isolated_installer_environment(monkeypatch):
    monkeypatch.delenv('DATABASE_URL', raising=False)


def shell(code, tmp_path, **variables):
    return subprocess.run(['bash', '-c', 'source "$MASTER"\n' + code],
        env={**os.environ, 'MASTER': str(MASTER), 'APP_ROOT': str(tmp_path / 'app-root'),
             'CONFIG_DIR': str(tmp_path / 'etc'), 'SYSTEMD_DIR': str(tmp_path / 'units'),
             **{key: str(value) for key, value in variables.items()}},
        capture_output=True, text=True, timeout=15)


def test_master_dry_run_is_noninteractive_and_tunnel_is_only_reference(tmp_path):
    result = subprocess.run(['bash', str(MASTER), '--dry-run'], input='', text=True,
        capture_output=True, timeout=10,
        env={**os.environ, 'CONFIG_DIR': str(tmp_path / 'etc'), 'APP_ROOT': str(tmp_path / 'app'),
             'PUBLIC_URL': 'https://tld.example.test', 'AUTHENTIK_CLIENT_SECRET': 'never-print-this'})
    assert result.returncode == 0, result.stderr
    assert 'APP_PORT=8080' in result.stdout
    assert 'APP_HOST=127.0.0.1' in result.stdout
    assert 'PUBLIC_URL=https://tld.example.test' in result.stdout
    assert 'AUTH_URL=http://localhost:8080' in result.stdout
    assert 'never-print-this' not in result.stdout + result.stderr
    assert not (tmp_path / 'etc').exists()


def test_dry_run_without_python_fails_before_reading_configuration(tmp_path):
    tool_dir = tmp_path / 'bin'
    tool_dir.mkdir()
    os.symlink('/usr/bin/dirname', tool_dir / 'dirname')
    result = subprocess.run(
        ['/bin/bash', '-c', 'source "$MASTER"; main --dry-run'],
        env={**os.environ, 'MASTER': str(MASTER), 'PATH': str(tool_dir),
             'CONFIG_DIR': str(tmp_path / 'etc')},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0
    assert 'Python 3 is required' in result.stderr
    assert not (tmp_path / 'etc').exists()


def test_saved_defaults_are_read_as_data_not_shell(tmp_path):
    config = tmp_path / 'install.conf'
    marker = tmp_path / 'executed'
    config.write_text(f'APP_PORT=8181\nPUBLIC_URL=\nUNUSED=$(touch {marker})\n')
    config.chmod(0o640)
    result = shell('collect_options\nprint_summary', tmp_path, INSTALL_CONF=config)
    assert result.returncode == 0, result.stderr
    assert 'APP_PORT=8181' in result.stdout
    assert 'PUBLIC_URL=\n' in result.stdout
    assert not marker.exists()


def test_update_reuses_installed_configuration_without_prompts(tmp_path):
    env = tmp_path / 'tld-web.env'
    prompt_log = tmp_path / 'prompts'
    app_root = tmp_path / 'installed-app'
    env.write_text('\n'.join([
        f'APP_ROOT={app_root}', 'APP_HOST=0.0.0.0', 'APP_ALLOWED_SUBNET=192.168.100.0/24',
        'APP_PORT=8181', 'API_PORT=8100', 'APP_USER=tld-web', 'CREATE_USER=1',
        'INSTALL_REDIS=0', 'REDIS_URL=redis://10.0.0.5:6379/2', 'APP_REF=latest',
        'INSTALL_METHOD=source', 'SOURCE_REPO=https://github.com/example/tdl-web.git',
        'PUBLIC_URL=https://tld.example.test', 'AUTH_URL=https://tld.example.test',
        'SAVE_DEFAULTS=0', 'SERVICE_WEB=web-unit', 'SERVICE_API=api-unit',
        'SERVICE_WORKER=worker-unit', 'SERVICE_NETWORK=network-unit',
    ]) + '\n')
    env.chmod(0o600)
    result = shell('''
ACTION=update
unset APP_ROOT APP_PORT APP_HOST APP_ALLOWED_SUBNET API_PORT APP_USER CREATE_USER
unset INSTALL_REDIS REDIS_URL APP_REF INSTALL_METHOD SOURCE_REPO PUBLIC_URL AUTH_URL
unset SAVE_DEFAULTS SERVICE_WEB SERVICE_API SERVICE_WORKER SERVICE_NETWORK
can_prompt() { return 0; }
read() { printf 'prompt\\n' >> "$PROMPT_LOG"; return 1; }
collect_options
options_json >/dev/null
[[ "$PROMPT_ADMIN_PASSWORD" == false ]]
print_summary
''', tmp_path, ENV_FILE=env, PROMPT_LOG=prompt_log)
    assert result.returncode == 0, result.stderr
    assert 'APP_ROOT=' + str(app_root) in result.stdout
    assert 'APP_HOST=0.0.0.0' in result.stdout
    assert 'APP_PORT=8181' in result.stdout
    assert 'AUTH_URL=https://tld.example.test' in result.stdout
    assert not prompt_log.exists()


@pytest.mark.parametrize('kind', ['service_owned', 'writable', 'symlink', 'fifo'])
def test_early_root_env_reads_reject_untrusted_input_before_paths(tmp_path, kind):
    env = tmp_path / 'input.env'
    env.write_text(f'APP_ROOT={tmp_path / "should-not-exist"}\n')
    env.chmod(0o600)
    if kind == 'service_owned':
        os.chown(env, 10001, 10001)
    elif kind == 'writable':
        env.chmod(0o660)
    elif kind == 'symlink':
        link = tmp_path / 'link.env'
        link.symlink_to(env)
        env = link
    else:
        env.unlink()
        os.mkfifo(env, 0o600)
    result = shell('collect_options\nmkdir -p "$APP_ROOT"', tmp_path, ENV_FILE=env)
    assert result.returncode != 0
    assert not (tmp_path / 'should-not-exist').exists()


def test_repair_refuses_service_writable_release_code(tmp_path):
    release = tmp_path / 'release'
    for name in ('backend/app/admin.py', 'scripts/configure-env.py', 'venv/bin/python'):
        target = release / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('fixture')
    (release / 'backend/app/admin.py').chmod(0o666)
    result = shell('RELEASE="$TEST_RELEASE"\nverify_release_code', tmp_path, TEST_RELEASE=release)
    assert result.returncode != 0
    assert 'root' in result.stderr


def test_repair_refuses_code_directory_link_outside_release(tmp_path):
    release = tmp_path / 'release'
    for name in ('backend', 'scripts', 'venv'):
        (release / name).mkdir(parents=True)
    attacker = tmp_path / 'replaceable'
    (attacker / 'root-owned').mkdir(parents=True)
    os.chown(attacker, 10001, 10001)
    (release / 'backend' / 'app').symlink_to(attacker / 'root-owned')
    result = shell('RELEASE="$TEST_RELEASE"\nverify_release_code', tmp_path, TEST_RELEASE=release)
    assert result.returncode != 0


@pytest.mark.parametrize('untrusted', ['file_target_parent', 'release', 'release_parent'])
def test_repair_rejects_replaceable_root_code_before_helper(tmp_path, untrusted):
    release = tmp_path / 'releases' / 'candidate'
    for name in ('backend', 'scripts', 'venv'):
        (release / name).mkdir(parents=True)
    marker = tmp_path / 'executed-helper'
    target = release / 'scripts' / 'configure-env.py'
    target.write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n')
    target.chmod(0o600)
    if untrusted == 'file_target_parent':
        outside = tmp_path / 'service-owned'
        outside.mkdir()
        moved = outside / 'root-owned.py'
        target.rename(moved)
        target.symlink_to(moved)
        os.chown(outside, 10001, 10001)
        assert moved.stat().st_uid == 0
    else:
        os.chown(release if untrusted == 'release' else release.parent, 10001, 10001)
    result = shell('RELEASE="$TEST_RELEASE"\nverify_release_code\npython3 "$RELEASE/scripts/configure-env.py"',
                   tmp_path, TEST_RELEASE=release)
    assert result.returncode != 0
    assert not marker.exists()


def test_repair_rejects_replaceable_intermediate_symlink_hop(tmp_path):
    release = tmp_path / 'releases' / 'candidate'
    for name in ('backend', 'scripts', 'venv'):
        (release / name).mkdir(parents=True)
    marker = tmp_path / 'executed-helper'
    trusted = tmp_path / 'trusted-root'
    trusted.mkdir()
    final = trusted / 'configure-env.py'
    final.write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n')
    final.chmod(0o600)
    outside = tmp_path / 'service-owned'
    outside.mkdir()
    hop = outside / 'hop.py'
    hop.symlink_to(final)
    os.chown(outside, 10001, 10001)
    target = release / 'scripts' / 'configure-env.py'
    target.symlink_to(hop)
    assert final.stat().st_uid == 0
    result = shell('RELEASE="$TEST_RELEASE"\nverify_release_code\npython3 "$RELEASE/scripts/configure-env.py"',
                   tmp_path, TEST_RELEASE=release)
    assert result.returncode != 0
    assert not marker.exists()


def test_repair_rejects_service_owned_ancestor_link_in_sticky_directory(tmp_path):
    release = tmp_path / 'trusted' / 'candidate'
    for name in ('backend', 'scripts', 'venv'):
        (release / name).mkdir(parents=True)
    sticky = tmp_path / 'sticky'
    sticky.mkdir()
    sticky.chmod(0o1777)
    alias = sticky / 'release'
    alias.symlink_to(release.parent)
    os.lchown(alias, 10001, 10001)
    result = shell('RELEASE="$TEST_RELEASE/candidate"\nverify_release_code',
                   tmp_path, TEST_RELEASE=alias)
    assert result.returncode != 0
    assert 'Enlace de código modificable' in result.stderr


def test_repair_rejects_dotdot_after_symlink_hop(tmp_path):
    release = tmp_path / 'releases' / 'candidate'
    for name in ('backend', 'scripts', 'venv', 'frontend'):
        (release / name).mkdir(parents=True)
    marker = tmp_path / 'executed-helper'
    outside = tmp_path / 'service-owned'
    (outside / 'dir').mkdir(parents=True)
    payload = outside / 'evil.py'
    payload.write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n')
    payload.chmod(0o600)
    (release / 'frontend' / 'link').symlink_to(outside / 'dir')
    (release / 'frontend' / 'evil.py').write_text('pass\n')
    target = release / 'scripts' / 'configure-env.py'
    target.symlink_to('../frontend/link/../evil.py')
    os.chown(outside, 10001, 10001)
    result = shell('RELEASE="$TEST_RELEASE"\nverify_release_code\npython3 "$RELEASE/scripts/configure-env.py"',
                   tmp_path, TEST_RELEASE=release)
    assert result.returncode != 0
    assert not marker.exists()


def test_repair_accepts_trusted_root_release_with_venv_interpreter_link(tmp_path):
    import sys
    release = tmp_path / 'releases' / 'candidate'
    for name in ('backend', 'scripts', 'venv/bin', 'venv/lib'):
        (release / name).mkdir(parents=True)
    (release / 'venv/bin/python').symlink_to(Path(sys.executable).resolve())
    (release / 'venv/lib64').symlink_to('lib')
    result = shell('RELEASE="$TEST_RELEASE"\nverify_release_code\n"$RELEASE/venv/bin/python" -c "print(123)"',
                   tmp_path, TEST_RELEASE=release)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == '123'


@pytest.mark.parametrize('assignment', ['APP_ROOT=/', 'APP_PORT=70000',
    'PUBLIC_URL=http://example.test', 'APP_USER=root', 'APP_REF=--upload-pack=bad',
    'APP_ROOT=/opt/../etc', 'INSTALL_METHOD=unknown', 'APP_ALLOWED_SUBNET=0.0.0.0/0'])
def test_invalid_options_are_rejected(tmp_path, assignment):
    result = shell(f'collect_options\n{assignment}\nvalidate_options', tmp_path)
    assert result.returncode != 0


def test_port_collision_is_reported(tmp_path):
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        result = shell('collect_options\ncheck_port "$APP_PORT"', tmp_path,
                       APP_PORT=listener.getsockname()[1])
    assert result.returncode != 0
    assert 'puerto' in (result.stdout + result.stderr).lower()


def test_units_use_loopback_selected_user_and_separate_processes(tmp_path):
    units = tmp_path / 'units'
    units.mkdir()
    result = shell('collect_options\nNODE_BINARY="$APP_ROOT/tools/node/bin/node"\nrender_units "$SYSTEMD_DIR"',
                   tmp_path, APP_PORT=8181, API_PORT=8182, APP_USER='operator')
    assert result.returncode == 0, result.stderr
    web = (units / 'tld-web.service').read_text()
    api = (units / 'tld-web-api.service').read_text()
    worker = (units / 'tld-web-worker.service').read_text()
    assert 'User=operator' in web
    assert 'HOSTNAME=127.0.0.1 PORT=8181' in web
    assert '--host 127.0.0.1 --port 8182' in api
    assert 'app.rq_worker' in worker
    assert '0.0.0.0' not in web + api + worker
    migrate = (units / 'tld-web-migrate.service').read_text()
    assert 'Type=oneshot' in migrate and 'alembic upgrade head' in migrate
    assert 'Requires=tld-web-migrate.service' in api + worker
    assert 'Requires=tld-web-api.service' in web
    for unit in (api, worker, migrate):
        assert 'EnvironmentFile=' + str(tmp_path / 'etc' / 'runtime.env') in unit
    assert 'EnvironmentFile=' + str(tmp_path / 'etc' / 'web.env') in web
    for unit in (api, worker, web, migrate):
        assert 'tld-web.env' not in unit


def test_external_redis_has_no_local_systemctl_or_configuration_changes(tmp_path):
    log = tmp_path / 'commands'
    result = shell('''
collect_options
systemctl() { echo "$*" >> "$COMMAND_LOG"; }
configure_redis
''', tmp_path, INSTALL_REDIS=0, REDIS_URL='redis://external.test:6379/2', COMMAND_LOG=log)
    assert result.returncode == 0, result.stderr
    assert not log.exists()


def test_runtime_configuration_preserves_secret_and_does_not_infer_auth_url(tmp_path):
    env = tmp_path / 'existing.env'
    env.write_text('AUTH_SECRET=keep-session-key\nAUTHENTIK_CLIENT_SECRET=keep-client-secret\n'
                   'AUTHENTIK_CLIENT_ID=client\nAUTHENTIK_ISSUER=https://identity.test/application/o/tdl/\n'
                   'DOWNLOADS_DIR=/mnt/existing\n')
    env.chmod(0o640)
    candidate = tmp_path / 'candidate.env'
    result = shell('collect_options\nwrite_environment "$CANDIDATE"', tmp_path,
        ENV_FILE=env, CANDIDATE=candidate, SOURCE_DIR=ROOT, PUBLIC_URL='https://reference.test',
        NODE_BINARY='/opt/node/bin/node', APP_UID='10001', APP_GID='10001')
    assert result.returncode == 0, result.stderr
    values = dict(line.split('=', 1) for line in candidate.read_text().splitlines())
    assert values['AUTH_SECRET'] == 'keep-session-key'
    assert values['AUTHENTIK_ENABLED'] == 'false'
    assert 'AUTHENTIK_CLIENT_SECRET' not in values
    assert values['DOWNLOADS_DIR'] == '/mnt/existing'
    assert values['PUBLIC_URL'] == 'https://reference.test'
    assert values['AUTH_URL'] == 'http://localhost:8080'
    assert values['REDIS_URL'] == 'redis://127.0.0.1:6379/0'
    assert 'WEB_PASSWORD' not in values
    assert 'SECRET_KEY' not in values


def test_local_configuration_needs_no_provider_and_never_prints_password(tmp_path):
    result = shell('''
collect_options
APP_GROUP="$(id -gn)"
ensure_oidc
write_environment "$ENV_FILE"
''', tmp_path, SOURCE_DIR=ROOT, ASSUME_YES=1)
    assert result.returncode == 0, result.stderr
    env = tmp_path / 'etc' / 'tld-web.env'
    values = dict(line.split('=', 1) for line in env.read_text().splitlines())
    password = Path(values['ADMIN_PASSWORD_FILE'])
    assert len(password.read_text().strip()) >= 12
    assert str(password) in result.stdout and 'sudo cat --' in result.stdout
    assert password.read_text().strip() not in result.stdout + result.stderr
    assert env.stat().st_mode & 0o777 == 0o600
    assert password.stat().st_mode & 0o777 == 0o600


def test_bootstrap_passes_only_protected_paths_to_root_cli(tmp_path):
    root = tmp_path / 'app-root'
    executable = root / 'release' / 'venv' / 'bin' / 'python'
    executable.parent.mkdir(parents=True)
    log = tmp_path / 'argv'
    executable.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$ARGV_LOG"\n')
    executable.chmod(0o755)
    env = tmp_path / 'etc' / 'tld-web.env'
    env.parent.mkdir()
    password = env.parent / 'initial-password'
    password.write_text('fixture-password-private\n')
    password.chmod(0o600)
    env.write_text(f'ADMIN_USERNAME=operator\nADMIN_PASSWORD_FILE={password}\n')
    env.chmod(0o600)
    result = shell('collect_options\nRELEASE="$APP_ROOT/release"\nbootstrap_admin', tmp_path, ARGV_LOG=log)
    assert result.returncode == 0, result.stderr
    argv = log.read_text().splitlines()
    assert argv[:3] == ['-m', 'app.admin', 'create-admin']
    assert argv[argv.index('--env-file') + 1] == str(env)
    assert argv[argv.index('--password-file') + 1] == str(password)
    assert 'fixture-password-private' not in log.read_text() + result.stdout + result.stderr


def test_yes_and_piped_dry_run_flags_create_no_secrets(tmp_path):
    for command in ([str(MASTER)], []):
        args = ['bash', *command, '--dry-run', '--yes', '--fresh', '--admin-username', 'operator',
                '--admin-password-file', str(tmp_path / 'private-password')]
        result = subprocess.run(args if command else ['bash', '-s', '--', *args[1:]],
            input='' if command else MASTER.read_text(), text=True, capture_output=True, timeout=10,
            env={**os.environ, 'APP_ROOT': str(tmp_path / 'app'), 'CONFIG_DIR': str(tmp_path / 'config')})
        assert result.returncode == 0, result.stderr
    assert not (tmp_path / 'app').exists()
    assert not (tmp_path / 'config').exists()
    assert not (tmp_path / 'private-password').exists()


def test_password_prompt_uses_pty_without_echo_and_preserves_on_repair(tmp_path):
    import pty
    import select
    import time

    terminal, child = pty.openpty()
    password = 'Interactive-private-password-2026'
    process = subprocess.Popen(['bash', '-c', 'source "$MASTER"; init_input; '
        'ASSUME_YES=1; collect_options; ASSUME_YES=0; write_environment "$ENV_FILE"'],
        stdin=child, stdout=child, stderr=child, start_new_session=True,
        env={**os.environ, 'MASTER': str(MASTER), 'SOURCE_DIR': str(ROOT), 'APP_ROOT': str(tmp_path / 'app-root'),
             'CONFIG_DIR': str(tmp_path / 'etc')})
    os.close(child)
    transcript = b''
    try:
        deadline = time.monotonic() + 10
        while b'Contrase' not in transcript and time.monotonic() < deadline:
            if select.select([terminal], [], [], 0.1)[0]:
                transcript += os.read(terminal, 65536)
        assert b'Contrase' in transcript
        os.write(terminal, (password + '\n').encode())
        process.wait(timeout=10)
        while select.select([terminal], [], [], 0)[0]:
            try:
                transcript += os.read(terminal, 65536)
            except OSError:
                break
        assert process.returncode == 0, transcript.decode(errors='replace')
        assert password.encode() not in transcript
        password_file = tmp_path / 'etc' / 'admin-password'
        assert password_file.read_text().strip() == password
        repair = shell('collect_options\nwrite_environment "$ENV_FILE"', tmp_path, SOURCE_DIR=ROOT, ASSUME_YES=1)
        assert repair.returncode == 0, repair.stderr
        assert password_file.read_text().strip() == password
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(terminal)


def test_secret_directory_writable_by_service_is_rejected(tmp_path):
    if os.geteuid() != 0:
        pytest.skip('Root directory trust guard requires root')
    config = tmp_path / 'etc'
    config.mkdir(mode=0o777)
    config.chmod(0o777)
    result = shell('collect_options\nwrite_environment "$ENV_FILE"', tmp_path, SOURCE_DIR=ROOT)
    assert result.returncode != 0
    assert not (config / 'admin-password').exists()


def test_generated_keys_are_api_readable_but_env_and_password_are_root_only():
    import tempfile

    if os.geteuid() != 0:
        pytest.skip('UID permission probe requires root')
    with tempfile.TemporaryDirectory(prefix='tdl-bootstrap-permissions-') as temporary:
        directory = Path(temporary)
        directory.chmod(0o755)
        result = shell('umask 077\ncollect_options\nwrite_environment "$ENV_FILE"', directory,
                       SOURCE_DIR=ROOT, ASSUME_YES=1, APP_UID=10001, APP_GID=10001)
        assert result.returncode == 0, result.stderr
        env = directory / 'etc' / 'tld-web.env'
        values = dict(line.split('=', 1) for line in env.read_text().splitlines())
        probe = subprocess.run(['python3', '-c', '''
import sys
from pathlib import Path
for raw in sys.argv[1:3]:
    assert Path(raw).read_bytes()
for raw in sys.argv[3:]:
    try:
        Path(raw).read_bytes()
    except PermissionError:
        pass
    else:
        raise AssertionError('service can read root-only material')
''', values['JWT_PRIVATE_KEY_FILE'], values['JWT_PUBLIC_KEY_FILE'], str(env), values['ADMIN_PASSWORD_FILE']],
            user=10001, group=10001, capture_output=True, text=True)
        assert probe.returncode == 0, probe.stderr


def test_legacy_fresh_initial_env_and_candidate_share_one_identity(tmp_path):
    legacy = tmp_path / 'legacy.env'
    legacy.write_text(f'DATABASE_URL=sqlite:///{tmp_path}/old.sqlite3\n')
    legacy.chmod(0o640)
    result = shell('''
collect_options
APP_GROUP="$(id -gn)"
SAVE_DEFAULTS=0
prepare_environment
write_environment "$TEST_CANDIDATE"
''', tmp_path, SOURCE_DIR=ROOT, FRESH=1, LEGACY_ENV_FILE=legacy, TEST_CANDIDATE=tmp_path / 'candidate')
    assert result.returncode == 0, result.stderr
    first = dict(line.split('=', 1) for line in (tmp_path / 'etc' / 'tld-web.env').read_text().splitlines())
    second = dict(line.split('=', 1) for line in (tmp_path / 'candidate').read_text().splitlines())
    names = ('DATABASE_URL', 'AUTH_SECRET', 'TDL_POSTGRES_PASSWORD', 'TDL_POSTGRES_ADMIN_PASSWORD',
             'INSTALLATION_ID', 'RQ_QUEUE_NAME', 'ADMIN_PASSWORD_FILE', 'JWT_PRIVATE_KEY_FILE')
    assert all(first[name] == second[name] for name in names)


def test_canonical_env_symlink_is_rejected(tmp_path):
    config = tmp_path / 'etc'
    config.mkdir()
    target = tmp_path / 'target.env'
    target.write_text('AUTH_SECRET=keep\n')
    (config / 'tld-web.env').symlink_to(target)
    result = shell('collect_options\nvalidate_options', tmp_path)
    assert result.returncode != 0


def test_repair_adds_bootstrap_file_in_config_not_temporary_candidate_directory(tmp_path):
    config = tmp_path / 'etc'
    config.mkdir()
    (config / 'tld-web.env').write_text('AUTH_SECRET=keep-existing-session-secret\n')
    (config / 'tld-web.env').chmod(0o640)
    stage = tmp_path / 'stage'
    stage.mkdir()
    candidate = stage / 'candidate.env'
    result = shell('collect_options\nwrite_environment "$TEST_CANDIDATE"', tmp_path,
                   SOURCE_DIR=ROOT, TEST_CANDIDATE=candidate, ASSUME_YES=1)
    assert result.returncode == 0, result.stderr
    values = dict(line.split('=', 1) for line in candidate.read_text().splitlines())
    assert Path(values['ADMIN_PASSWORD_FILE']) == config / 'admin-password'
    assert (config / 'admin-password').is_file()
    assert not (stage / 'admin-password').exists()


def test_release_extraction_rejects_traversal(tmp_path):
    import io
    import tarfile

    archive = tmp_path / 'malicious.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        entry = tarfile.TarInfo('../escaped')
        entry.size = 4
        tar.addfile(entry, io.BytesIO(b'bad!'))
    result = shell('extract_release "$ARCHIVE" "$DESTINATION"', tmp_path,
                   ARCHIVE=archive, DESTINATION=tmp_path / 'extract')
    assert result.returncode != 0
    assert not (tmp_path / 'escaped').exists()


def test_defaults_file_never_contains_oidc_secret(tmp_path):
    result = shell('collect_options\nwrite_defaults "$INSTALL_CONF"', tmp_path,
                   AUTHENTIK_CLIENT_SECRET='not-an-install-default')
    assert result.returncode == 0, result.stderr
    content = (tmp_path / 'etc' / 'install.conf').read_text()
    assert 'not-an-install-default' not in content
    assert 'AUTHENTIK_CLIENT_SECRET' not in content
    assert 'APP_PORT=8080' in content


def test_candidate_native_values_are_explicit(tmp_path):
    result = shell('collect_options\noptions_json', tmp_path, PUBLIC_URL='https://reference.test')
    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values['APP_HOST'] == '127.0.0.1'
    assert values['PUBLIC_URL'] == 'https://reference.test'


def test_activation_without_installed_units_skips_idle_check(tmp_path):
    root = tmp_path / 'app-root'
    (root / 'new').mkdir(parents=True)
    config = tmp_path / 'etc'
    config.mkdir()
    env = config / 'tld-web.env'
    env.write_text('DATABASE_URL=postgresql://app:pw@127.0.0.1/app\n')
    env.chmod(0o600)
    candidate = tmp_path / 'candidate'
    candidate.write_text('AUTH_SECRET=new\n')
    candidate.chmod(0o600)
    log = tmp_path / 'commands'
    result = shell('''
collect_options
APP_GROUP="$(id -gn)"
NODE_BINARY=/usr/bin/node
WORK="$APP_ROOT/work"; mkdir -p "$WORK" "$SYSTEMD_DIR"
RELEASE="$APP_ROOT/new"
CANDIDATE="$TEST_CANDIDATE"
systemctl() { echo "$*" >> "$COMMAND_LOG"; }
data_admin() { echo "admin-$1" >> "$COMMAND_LOG"; return 1; }
configure_redis() { :; }
prepare_postgres() { :; }
prepare_runtime() { cp "$CANDIDATE" "$WORK/runtime.env"; cp "$CANDIDATE" "$WORK/web.env"; }
migrate_database() { :; }
bootstrap_admin() { :; }
render_units() {
    mkdir -p "$1"
    for unit in "${SERVICES[@]}" "$SERVICE_MIGRATE"; do : > "$1/$unit.service"; done
}
health_check() { :; }
activate_release
''', tmp_path, TEST_CANDIDATE=candidate, COMMAND_LOG=log, INSTALL_REDIS=0)
    assert result.returncode == 0, result.stderr
    events = log.read_text()
    assert 'admin-check-idle' not in events and 'admin-backup' not in events


@pytest.mark.parametrize('failure', ['backup', 'migration', 'bootstrap', 'health'])
@pytest.mark.parametrize('lan', [False, True])
def test_activation_failure_recovers_environment_units_and_services(tmp_path, failure, lan):
    root = tmp_path / 'app-root'
    (root / 'old').mkdir(parents=True)
    (root / 'new').mkdir()
    (root / 'current').symlink_to(root / 'old')
    config = tmp_path / 'etc'
    config.mkdir()
    original = 'AUTH_SECRET=original\nDATABASE_URL=postgresql://app:pw@localhost/old\n'
    (config / 'tld-web.env').write_text(original)
    (config / 'tld-web.env').chmod(0o600)
    units = tmp_path / 'units'
    units.mkdir()
    (units / 'tld-web.service').write_text('old web unit')
    (units / 'tld-web-api.service').write_text('old api unit')
    (units / 'tld-web-worker.service').write_text('old worker unit')
    if lan:
        (units / 'tld-web-network.service').write_text('old firewall unit')
        (config / 'network.nft').write_text('old firewall configuration')
    candidate = tmp_path / 'candidate'
    candidate.write_text('AUTH_SECRET=new\n')
    candidate.chmod(0o600)
    log = tmp_path / 'commands'
    result = shell('''
collect_options
APP_GROUP="$(id -gn)"
NODE_BINARY=/usr/bin/node
WORK="$APP_ROOT/work"; mkdir -p "$WORK"
RELEASE="$APP_ROOT/new"
CANDIDATE="$TEST_CANDIDATE"
if [[ "$APP_HOST" == 0.0.0.0 ]]; then render_firewall "$WORK/network.nft"; fi
systemctl() { echo "$*" >> "$COMMAND_LOG"; }
data_admin() {
    echo "admin-$1" >> "$COMMAND_LOG"
    if [[ "$1" == backup ]]; then
        [[ "$FAILURE" != backup ]] || return 1
        mkdir -p "$APP_ROOT/backups/snapshot"
        echo "$APP_ROOT/backups/snapshot"
    fi
}
configure_redis() { :; }
prepare_postgres() { :; }
prepare_runtime() { cp "$CANDIDATE" "$WORK/runtime.env"; }
migrate_database() {
    [[ "$(readlink "$APP_ROOT/current")" == "$APP_ROOT/old" ]] || exit 81
    [[ "$(env_read "$ENV_FILE" AUTH_SECRET)" == original ]] || exit 82
    echo migration >> "$COMMAND_LOG"
    [[ "$FAILURE" != migration ]]
}
bootstrap_admin() {
    [[ "$(readlink "$APP_ROOT/current")" == "$APP_ROOT/old" ]] || exit 83
    [[ "$FAILURE" != bootstrap ]]
}
health_check() { [[ "$FAILURE" != health ]]; }
activate_release
''', tmp_path, TEST_CANDIDATE=candidate, COMMAND_LOG=log, FAILURE=failure, INSTALL_REDIS=0,
        APP_HOST='0.0.0.0' if lan else '127.0.0.1')
    assert result.returncode != 0
    assert result.returncode not in (81, 82, 83)
    assert (config / 'tld-web.env').read_text() == original
    assert (units / 'tld-web.service').read_text() == 'old web unit'
    assert (root / 'current').resolve() == root / 'old'
    expected = 'start ' + ('tld-web-network ' if lan else '') + 'tld-web-api tld-web-worker tld-web'
    assert expected in log.read_text()
    assert 'restore-database' not in log.read_text()
    if failure != 'backup':
        events = log.read_text()
        assert events.index('stop tld-web') < events.index('admin-backup') < events.index('migration')
    if lan:
        assert (config / 'network.nft').read_text() == 'old firewall configuration'
        assert (units / 'tld-web-network.service').read_text() == 'old firewall unit'


def test_repair_finds_versioned_binaries_when_env_paths_are_missing(tmp_path):
    root = tmp_path / 'app-root'
    release = root / 'releases' / '20260101T000000-1'
    standalone = release / 'frontend' / '.next' / 'standalone'
    standalone.mkdir(parents=True)
    (standalone / 'server.js').write_text('')
    (release / 'venv' / 'bin').mkdir(parents=True)
    python = release / 'venv' / 'bin' / 'python'
    python.write_text('#!/bin/sh\n')
    python.chmod(0o755)
    node = root / 'tools' / 'node-24.19.0-x64' / 'bin' / 'node'
    node.parent.mkdir(parents=True)
    node.write_text('#!/bin/sh\n')
    node.chmod(0o755)
    tdl = root / 'tools' / 'tdl-0.20.4-64bit' / 'tdl'
    tdl.parent.mkdir(parents=True)
    tdl.write_text('#!/bin/sh\n')
    tdl.chmod(0o755)
    (root / 'current').symlink_to(release)
    config = tmp_path / 'etc'
    config.mkdir()
    env = config / 'tld-web.env'
    env.write_text('AUTH_SECRET=x\nTDL_BINARY=/opt/tld-web/bin/tdl\n')
    env.chmod(0o600)
    result = shell('collect_options\nprepare_repair\necho "NODE=$NODE_BINARY"\necho "TDL=$TDL_BINARY"', tmp_path)
    assert result.returncode == 0, result.stderr
    assert f'NODE={node}' in result.stdout
    assert f'TDL={tdl}' in result.stdout


def test_repair_does_not_fetch_or_build(tmp_path):
    result = shell('''
collect_options
ACTION=repair
preflight() { :; }
prepare_layout() { :; }
check_service_ports() { :; }
ensure_oidc() { :; }
prepare_candidate() { :; }
prepare_environment() { :; }
prepare_repair() { echo repaired; }
verify_release_code() { :; }
activate_release() { :; }
resolve_source() { exit 91; }
build_release() { exit 92; }
run_installation
''', tmp_path)
    assert result.returncode == 0, result.stderr
    assert 'repaired' in result.stdout


def test_fresh_legacy_activation_never_opens_or_restores_sqlite(tmp_path):
    root, config = tmp_path / 'app-root', tmp_path / 'etc'
    (root / 'old').mkdir(parents=True)
    (root / 'current').symlink_to(root / 'old')
    config.mkdir()
    sqlite = root / 'legacy.sqlite3'
    sqlite.write_bytes(b'preserve old state')
    env = config / 'tld-web.env'
    original = f'DATABASE_URL=sqlite:///{sqlite}\n'
    env.write_text(original)
    env.chmod(0o600)
    result = shell('''
collect_options
WORK="$APP_ROOT/work"; mkdir "$WORK" "$SYSTEMD_DIR"
RELEASE="$APP_ROOT/new"
systemctl() { :; }
data_admin() { exit 91; }
prepare_postgres() { echo prepared-fresh; }
prepare_runtime() { :; }
migrate_database() { return 1; }
activate_release
''', tmp_path, FRESH=1, INSTALL_REDIS=0)
    assert result.returncode == 1
    assert 'prepared-fresh' in result.stdout
    assert sqlite.read_bytes() == b'preserve old state'
    assert env.read_text() == original
    assert (root / 'current').resolve() == root / 'old'


def test_empty_input_accepts_prompt_default_using_pty(tmp_path):
    import pty

    master, terminal = pty.openpty()
    try:
        process = subprocess.Popen(['bash', '-c', f'source "{MASTER}"; prompt_default Puerto 8080'],
                                   stdin=terminal, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        os.write(master, b'\n')
        stdout, _ = process.communicate(timeout=5)
        assert stdout == b'8080'
    finally:
        os.close(master)
        os.close(terminal)


def test_checksum_rejects_corrupted_binary(tmp_path):
    artifact = tmp_path / 'binary.tar.gz'
    artifact.write_bytes(b'corrupt')
    manifest = tmp_path / 'SHA256SUMS'
    manifest.write_text(f'{"0" * 64}  binary.tar.gz\n')
    result = shell('verify_checksum "$ARTIFACT" "$MANIFEST"', tmp_path,
                   ARTIFACT=artifact, MANIFEST=manifest)
    assert result.returncode != 0
    assert 'Checksum' in result.stderr


def test_binary_downloads_only_follow_https_redirects(tmp_path):
    log = tmp_path / 'curl-args'
    result = shell('''
curl() { printf '%s\\n' "$*" >> "$CURL_LOG"; }
WORK="$APP_ROOT/work"; mkdir -p "$WORK"
fetch https://example.test/archive.tar.gz "$WORK/archive"
fetch_asset https://api.github.com/repos/owner/repo/releases/assets/1 "$WORK/asset"
''', tmp_path, CURL_LOG=log)
    assert result.returncode == 0, result.stderr
    calls = log.read_text().splitlines()
    assert len(calls) == 2
    assert all("--proto-redir =https" in call for call in calls)


def test_master_refuses_overlapping_data_and_code(tmp_path):
    config = tmp_path / 'etc'
    config.mkdir()
    (config / 'tld-web.env').write_text('DATA_DIR=/etc\n')
    (config / 'tld-web.env').chmod(0o600)
    result = shell('collect_options\nvalidate_data_paths', tmp_path)
    assert result.returncode != 0
    assert 'datos' in result.stderr.lower()


def test_existing_account_uses_its_primary_group_for_units(tmp_path):
    result = shell('''
collect_options
NODE_BINARY=/usr/bin/node
APP_GROUP=shared-services
render_units "$SYSTEMD_DIR"
''', tmp_path, APP_USER='operator')
    assert result.returncode == 0, result.stderr
    assert 'Group=shared-services' in (tmp_path / 'units' / 'tld-web.service').read_text()


def test_private_release_uses_authenticated_asset_api(tmp_path):
    root = tmp_path / 'app-root'
    root.mkdir()
    result = shell('''
collect_options
WORK="$APP_ROOT/work"; mkdir "$WORK"
NODE_ARCH=x64
INSTALL_METHOD=release
curl() {
    local out='' previous='' value
    for value in "$@"; do
        [[ "$previous" != -o ]] || out="$value"
        previous="$value"
    done
    [[ "$*" == *'--proto =https'* && "$*" == *'--proto-redir =https'* ]] || return 24
    if [[ "$*" == *'/releases/tags/v1'* ]]; then
        cat > "$out" <<'JSON'
{"tag_name":"v1","assets":[{"name":"tld-web-linux-x64.tar.gz","url":"https://api.github.com/repos/owner/repo/releases/assets/1","browser_download_url":"https://github.com/private/asset"},{"name":"SHA256SUMS","url":"https://api.github.com/repos/owner/repo/releases/assets/2","browser_download_url":"https://github.com/private/checksum"}]}
JSON
        printf 200
    else
        [[ "$*" == *'Authorization: Bearer test-token'* && "$*" == *'Accept: application/octet-stream'* && "$*" == *'api.github.com'* ]] || return 23
        touch "$out"
    fi
}
verify_checksum() { :; }
extract_release() {
    mkdir -p "$2/backend" "$2/scripts"
    touch "$2/backend/requirements.txt" "$2/scripts/configure-env.py" "$2/scripts/data-admin.py"
}
resolve_source
echo "$RESOLVED_METHOD"
''', tmp_path, APP_REF='v1', GH_TOKEN='test-token')
    assert result.returncode == 0, result.stderr
    assert 'release' in result.stdout


def test_database_parent_cannot_be_system_configuration(tmp_path):
    config = tmp_path / 'etc'
    config.mkdir()
    (config / 'tld-web.env').write_text('DATABASE_URL=sqlite:////etc/database.sqlite3\n')
    (config / 'tld-web.env').chmod(0o600)
    result = shell('collect_options\nvalidate_data_paths', tmp_path)
    assert result.returncode != 0
    assert 'datos' in result.stderr.lower()


def test_optional_oidc_configuration_does_not_fetch_discovery(tmp_path):
    result = shell('''
collect_options
WORK="$APP_ROOT/work"; mkdir -p "$WORK"
fetch() { exit 91; }
ensure_oidc
write_environment "$ENV_FILE"
''', tmp_path, SOURCE_DIR=ROOT, AUTHENTIK_ENABLED='true', AUTHENTIK_ISSUER='https://identity.test/application/o/tdl/',
        AUTHENTIK_CLIENT_ID='client', AUTHENTIK_CLIENT_SECRET='secret')
    assert result.returncode == 0, result.stderr
    assert 'AUTHENTIK_ENABLED=true' in (tmp_path / 'etc' / 'tld-web.env').read_text()


def test_layout_aliases_preserve_existing_app_directory(tmp_path):
    root = tmp_path / 'app-root'
    (root / 'app').mkdir(parents=True)
    marker = root / 'app' / 'keep'
    marker.write_text('existing')
    result = shell('collect_options\nlink_layout_aliases', tmp_path)
    assert result.returncode == 0, result.stderr
    assert marker.read_text() == 'existing'
    assert (root / 'config').is_symlink()
    assert os.readlink(root / 'config') == str(tmp_path / 'etc')


def test_first_run_creates_complete_local_env_without_authentik(tmp_path):
    root = tmp_path / 'app-root'
    root.mkdir()
    result = shell('''
collect_options
APP_GROUP="$(id -gn)"
WORK="$APP_ROOT/work"; mkdir "$WORK"
prepare_environment
ensure_oidc
''', tmp_path, SOURCE_DIR=ROOT, ASSUME_YES=1)
    assert result.returncode == 0, result.stderr
    env = tmp_path / 'etc' / 'tld-web.env'
    assert env.exists(), result.stderr
    values = dict(line.split('=', 1) for line in env.read_text().splitlines())
    assert values['AUTH_URL'] == 'http://localhost:8080'
    assert values['COMMAND_TIMEOUT_SECONDS'] == '7200'
    assert values['DOWNLOAD_BATCH_SIZE'] == '100'
    assert len(values['AUTH_SECRET']) == 64
    assert os.readlink(root / '.env') == str(env)
    assert env.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / 'etc' / 'install.conf').exists()
    assert values['AUTH_SECRET'] not in result.stdout + result.stderr
    assert values['AUTHENTIK_ENABLED'] == 'false'


def test_preparing_environment_preserves_existing_bytes_and_secret(tmp_path):
    config = tmp_path / 'etc'
    config.mkdir()
    env = config / 'tld-web.env'
    original = 'AUTH_SECRET=do-not-change\nCUSTOM_SETTING=keep\n'
    env.write_text(original)
    env.chmod(0o600)
    result = shell('collect_options\nprepare_environment', tmp_path)
    assert result.returncode == 0, result.stderr
    assert env.read_text() == original


def test_generated_configuration_does_not_cancel_next_install_attempt(tmp_path):
    config = tmp_path / 'etc'
    config.mkdir()
    (config / 'tld-web.env').write_text('AUTH_SECRET=generated\n')
    (config / 'tld-web.env').chmod(0o600)
    result = shell('id() { echo 0; }; run_installation() { echo "ACTION=$ACTION"; }; main --yes', tmp_path)
    assert result.returncode == 0, result.stderr
    assert 'ACTION=install' in result.stdout


def test_installed_application_keeps_noninteractive_cancel_default(tmp_path):
    config = tmp_path / 'etc'
    config.mkdir()
    (config / 'tld-web.env').write_text('AUTH_SECRET=generated\n')
    (config / 'tld-web.env').chmod(0o600)
    root = tmp_path / 'app-root'
    (root / 'release').mkdir(parents=True)
    (root / 'current').symlink_to(root / 'release')
    result = shell('run_installation() { exit 91; }; main --yes', tmp_path)
    assert result.returncode == 0
    assert 'Cancelado' in result.stdout


def test_piped_script_can_prompt_on_controlling_terminal(tmp_path):
    import fcntl
    import pty
    import termios

    master, terminal = pty.openpty()

    def attach_terminal():
        os.setsid()
        fcntl.ioctl(terminal, termios.TIOCSCTTY, 0)

    try:
        process = subprocess.Popen(['bash', '-c', f'source "{MASTER}"; init_input; prompt_default Puerto 8080'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=terminal, preexec_fn=attach_terminal)
        os.write(master, b'8181\n')
        stdout, _ = process.communicate(input=b'unused script input', timeout=5)
        assert stdout == b'8181'
    finally:
        os.close(master)
        os.close(terminal)


def test_lan_flag_exposes_only_frontend_and_requires_firewall(tmp_path):
    result = shell('main --lan --dry-run', tmp_path)
    assert result.returncode == 0, result.stderr
    assert 'APP_HOST=0.0.0.0' in result.stdout
    assert 'APP_ALLOWED_SUBNET=192.168.100.0/24' in result.stdout


def test_lan_units_require_persistent_firewall_before_web(tmp_path):
    result = shell('''
APP_HOST=0.0.0.0
collect_options
validate_options
NODE_BINARY=/usr/bin/node
render_units "$SYSTEMD_DIR"
render_firewall "$CONFIG_DIR/network.nft"
''', tmp_path)
    assert result.returncode == 0, result.stderr
    web = (tmp_path / 'units' / 'tld-web.service').read_text()
    api = (tmp_path / 'units' / 'tld-web-api.service').read_text()
    firewall = (tmp_path / 'units' / 'tld-web-network.service').read_text()
    rules = (tmp_path / 'etc' / 'network.nft').read_text()
    assert 'HOSTNAME=0.0.0.0 PORT=8080' in web
    assert 'Requires=tld-web-network.service' in web
    assert 'tld-web-network.service' in web.split('[Service]')[0]
    assert '--host 127.0.0.1 --port 8000' in api
    assert 'ExecStart=/usr/sbin/nft --file ' in firewall
    assert 'ip saddr 192.168.100.0/24 tcp dport 8080 accept' in rules
    assert 'tcp dport 8080 drop' in rules
    assert 'flush ruleset' not in rules


def test_firewall_failure_prevents_network_activation(tmp_path):
    result = shell('''
collect_options
WORK="$APP_ROOT/work"; mkdir -p "$WORK"
nft() { return 1; }
check_network_access
''', tmp_path, APP_HOST='0.0.0.0')
    assert result.returncode != 0
    assert 'firewall' in result.stderr.lower()
