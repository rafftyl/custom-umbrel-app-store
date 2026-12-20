"""Disposable internal-network end-to-end smoke test against real Allod ldk-server 0.8.0.

Tests the full Umbrel operator workflow without internet, real keys, or real funds:
1. Starts a disposable regtest allod-ldk-server container with a local mock Esplora server.
2. Runs hooks/pre-start on a fresh app data directory.
3. Runs hooks/provision-allod against the running allod-ldk-server container and verifies
   file permissions, refusal to overwrite, and least-privilege macaroon provisioning.
4. Writes LDK_SERVER_* settings + ENABLED and starts the real BitBlik coordinator through
   hooks/coordinator.sh alongside PostgreSQL and the monitoring dashboard.
5. Verifies the compiled coordinator connects to PostgreSQL, authenticates to ldk-server
   with v2 request-bound macaroons over pinned TLS, initializes schema, and starts
   SubscribeEvents cleanly, while the dashboard serves HTTP and connects realtime.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid
import yaml

APP = Path(__file__).resolve().parents[1] / 'rafftyl-custom-store-bitblik-coordinator'
IMAGES = yaml.safe_load((APP / 'docker-compose.yml').read_text(encoding='utf-8'))['services']
COORD = os.environ.get('BITBLIK_SMOKE_COORDINATOR_IMAGE', IMAGES['coordinator']['image'])
DASH = IMAGES['dashboard']['image']
PG = IMAGES['postgres']['image']
ALLOD_LDK = os.environ.get(
    'BITBLIK_SMOKE_ALLOD_LDK_IMAGE',
    'docker.io/allodme/allod-ldk-server:0.8.0@sha256:ae7ccb71b4d1ea217442b3ac8861da9f70cadf3f44011c9a3b605d4428ef679c',
)

name = 'bitblik-allod-' + uuid.uuid4().hex[:10]
containers = []


def docker(*args, check=True):
    return subprocess.run(['docker', *args], check=check, capture_output=True, text=True)


def run(suffix, image, args=(), env=None, volumes=None, entrypoint=None, user='1000:1000', labels=None):
    full = name + '-' + suffix
    cmd = ['run', '-d', '--name', full, '--network', name, '--network-alias', suffix,
           '--network-alias', full]
    if user:
        cmd += ['--user', user]
    if entrypoint is not None:
        cmd += ['--entrypoint', entrypoint]
    for k, v in (labels or {}).items():
        cmd += ['--label', f'{k}={v}']
    for k, v in (env or {}).items():
        cmd += ['-e', k + '=' + v]
    for host, guest in (volumes or {}).items():
        cmd += ['-v', str(host) + ':' + guest]
    docker(*cmd, image, *args)
    containers.append(full)
    return full


with tempfile.TemporaryDirectory(prefix='bitblik-allod-smoke-') as tmp:
    root = Path(tmp)
    os.chmod(root, 0o755)
    app_dir = root / 'app'
    for folder in ('coordinator', 'postgres', 'secrets'):
        d = app_dir / 'data' / folder
        d.mkdir(parents=True)
        os.chown(d, 1000, 1000)
    # Copy hooks into disposable app_dir so hooks/provision-allod resolves app_dir/data/coordinator.
    hooks_copy = app_dir / 'hooks'
    hooks_copy.mkdir()
    for hook in (APP / 'hooks').iterdir():
        dest = hooks_copy / hook.name
        dest.write_bytes(hook.read_bytes())
        os.chmod(dest, 0o755)

    ldk_data = root / 'ldk-data'
    ldk_handoff = root / 'ldk-handoff'
    for d in (ldk_data, ldk_handoff):
        d.mkdir()
        os.chown(d, 1000, 1000)

    subprocess.run(['bash', str(hooks_copy / 'pre-start')],
                   env=dict(os.environ, APP_DATA_DIR=str(app_dir)), check=True)
    docker('network', 'create', '--internal', name)
    try:
        # 1. Start minimal mock Esplora server using node/python inside existing images or python3?
        # Use dashboard's node or check python3 inside allod-ldk-server? Wait: host python3 isn't
        # on the internal docker network, so run a tiny node HTTP server using DASH image!
        mock_esplora_js = r"""
const http = require('http');
const H = '0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206';
const HDR = '0100000000000000000000000000000000000000000000000000000000000000000000003ba3edfd7a7b12b27ac72c3e67768f617fc81bc3888a51323a9fb8aa4b1e5e4adae5494dffff7f2002000000';
http.createServer((req, res) => {
  const p = (req.url || '').split('?')[0];
  if (p === '/blocks/tip/hash' || p === '/block-height/0') { res.end(H); }
  else if (p === '/blocks/tip/height') { res.end('0'); }
  else if (p === '/block/' + H + '/header') { res.end(HDR); }
  else if (p === '/block/' + H + '/status') { res.setHeader('Content-Type','application/json'); res.end(JSON.stringify({in_best_chain:true,height:0,next_best:null})); }
  else if (p === '/fee-estimates') { res.setHeader('Content-Type','application/json'); res.end(JSON.stringify({'1':1,'2':1,'6':1,'12':1,'144':1,'1008':1})); }
  else if (p.startsWith('/scripthash/') && p.endsWith('/txs')) { res.setHeader('Content-Type','application/json'); res.end('[]'); }
  else if (p.startsWith('/scripthash/')) { res.setHeader('Content-Type','application/json'); res.end(JSON.stringify({chain_stats:{funded_txo_count:0,funded_txo_sum:0,spent_txo_count:0,spent_txo_sum:0,tx_count:0},mempool_stats:{funded_txo_count:0,funded_txo_sum:0,spent_txo_count:0,spent_txo_sum:0,tx_count:0}})); }
  else { res.statusCode = 404; res.end('not found'); }
}).listen(18443, '0.0.0.0');
"""
        run('esplora', DASH, entrypoint='node', args=('-e', mock_esplora_js))

        ldk_name = name + '-ldk'
        ldk = run(
            'ldk', ALLOD_LDK,
            env={
                'LDK_NETWORK': 'regtest',
                'LDK_CHAIN': 'esplora',
                'LDK_ESPLORA_URL': 'http://esplora:18443',
                'LDK_SEED_HANDOFF': 'false',
                'LDK_GOSSIP': 'p2p',
                'LDK_TLS_HOSTS': f'{ldk_name},ldk-server,localhost,127.0.0.1',
                'LDK_GRPC_ADDRESS': '0.0.0.0:3536',
            },
            volumes={ldk_data: '/data', ldk_handoff: '/handoff'},
        )
        for _ in range(90):
            probe = docker('exec', '--user', '1000:1000', ldk,
                           'ldk-server-cli', '-c', '/data/config.toml', '-b', '127.0.0.1:3536',
                           'get-node-info', check=False)
            if probe.returncode == 0 and '"node_id"' in probe.stdout:
                break
            time.sleep(1)
        else:
            raise RuntimeError('allod-ldk-server did not become ready')

        # 2. Run real hooks/provision-allod against the running container.
        prov_env = dict(os.environ, ALLOD_LDK_CONTAINER=ldk)
        prov = subprocess.run(['bash', str(hooks_copy / 'provision-allod'), 'bitblik-smoke'],
                              env=prov_env, check=True, capture_output=True, text=True)
        assert f'LDK_SERVER_HOST={ldk}' in prov.stdout, prov.stdout
        mac_file = app_dir / 'data/coordinator/ldk-server.macaroon'
        id_file = app_dir / 'data/coordinator/ldk-macaroon-id'
        cert_file = app_dir / 'data/coordinator/ldk-tls.crt'
        for f in (mac_file, id_file, cert_file):
            assert f.is_file() and f.stat().st_size > 0, f'Missing {f}'
            assert (f.stat().st_mode & 0o777) == 0o600, f'Bad mode on {f}'
            assert f.stat().st_uid == 1000, f'Bad uid on {f}'
        assert not (app_dir / 'data/coordinator/admin.macaroon').exists()
        # Refuses to overwrite existing macaroon on second invocation.
        prov_again = subprocess.run(['bash', str(hooks_copy / 'provision-allod'), 'bitblik-smoke-2'],
                                    env=prov_env, check=False, capture_output=True, text=True)
        assert prov_again.returncode != 0 and 'already exists' in prov_again.stderr

        # 3. Configure settings.env and ENABLED as an Umbrel operator would.
        settings_path = app_dir / 'data/coordinator/settings.env'
        settings_path.write_text(
            "NAME='Smoke Allod Coordinator'\n"
            "PAYMENT_SYSTEM=blik\n"
            "CURRENCIES=PLN\n"
            "FRONTEND_DOMAIN=bitblik.app\n"
            "NOSTR_RELAYS=ws://127.0.0.1:1\n"
            "MIN_AMOUNT_SATS=1000\n"
            "MAX_AMOUNT_SATS=25000\n"
            "MAKER_FEE=0.5\n"
            "TAKER_FEE=0.5\n"
            "TERMS_OF_USAGE_NADDR=naddr1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq\n"
            f"LDK_SERVER_HOST={ldk}\n"
            "LDK_SERVER_PORT=3536\n"
            "LDK_SERVER_CERT_PATH=/state/ldk-tls.crt\n"
            "LDK_SERVER_MACAROON_PATH=/state/ldk-server.macaroon\n",
            encoding='utf-8',
        )
        os.chmod(settings_path, 0o600)
        os.chown(settings_path, 1000, 1000)
        enabled_path = app_dir / 'data/coordinator/ENABLED'
        enabled_path.write_text('', encoding='utf-8')
        os.chmod(enabled_path, 0o600)
        os.chown(enabled_path, 1000, 1000)

        # 4. Start Postgres.
        pg = run('postgres', PG, env={
            'POSTGRES_USER': 'postgres', 'POSTGRES_DB': 'bitblik',
            'POSTGRES_PASSWORD_FILE': '/secrets/postgres-password',
        }, volumes={
            app_dir / 'data/postgres': '/var/lib/postgresql/data',
            app_dir / 'data/secrets': '/secrets:ro',
            hooks_copy / 'init-db.sh': '/docker-entrypoint-initdb.d/10-bitblik.sh:ro',
        })
        for _ in range(60):
            if docker('exec', pg, 'pg_isready', '-h', '127.0.0.1', '-U', 'postgres', '-d', 'bitblik', check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError('PostgreSQL did not become ready')

        # 5. Start the REAL BitBlik coordinator through hooks/coordinator.sh!
        coordinator = run(
            'coordinator', COORD,
            entrypoint='/bin/sh',
            args=('/package/coordinator.sh',),
            env={
                'DB_HOST': 'postgres', 'DB_PORT': '5432', 'DB': 'bitblik', 'DB_USER': 'bitblik',
                'FLOW_DIR': '/app/flows', 'SIMPLEX_CHAT_EXEC': '', 'SIGNAL_CLI_EXEC': '',
            },
            volumes={
                app_dir / 'data/coordinator': '/state',
                app_dir / 'data/secrets/db-password': '/secrets/db-password:ro',
                hooks_copy: '/package:ro',
            },
        )
        coord_connected = False
        for _ in range(60):
            logs = docker('logs', coordinator, check=False)
            combined = logs.stdout + '\n' + logs.stderr
            if 'LDK Server connected' in combined or 'Connected to LDK Server' in combined or 'ldk-server' in combined.lower():
                r = docker('exec', pg, 'psql', '-U', 'postgres', '-d', 'bitblik', '-Atc',
                           "SELECT count(*) FROM information_schema.tables WHERE table_name IN ('offers','log_audit')",
                           check=False)
                if r.returncode == 0 and r.stdout.strip() == '2':
                    # Give event subscription a moment to surface any immediate auth/proto error.
                    time.sleep(3)
                    logs = docker('logs', coordinator, check=False)
                    combined = logs.stdout + '\n' + logs.stderr
                    coord_connected = True
                    break
            time.sleep(1)
        if not coord_connected:
            raise RuntimeError('Coordinator did not connect to ldk-server and initialize schema')

        # Assert exact ldk-server startup milestones and no auth/TLS/proto errors.
        logs = docker('logs', coordinator, check=False)
        combined = logs.stdout + '\n' + logs.stderr
        assert 'LDK_SERVER_MACAROON_PATH: /state/ldk-server.macaroon' in combined, combined
        assert 'PERMISSION_DENIED' not in combined and 'UNAUTHENTICATED' not in combined, combined
        assert 'ldk-server event stream connected.' in combined, combined
        assert f'Connected to ldk-server at {ldk}:3536' in combined, combined
        assert 'ldk-server payment backend connected.' in combined, combined
        assert 'CoordinatorService initialized with ldk-server backend' in combined, combined
        # Ensure coordinator container is still running cleanly (not crash-looping).
        running = docker('inspect', '--format', '{{.State.Running}}', coordinator).stdout.strip()
        assert running == 'true', f'Coordinator exited unexpectedly:\n{combined}'

        # 6. Start dashboard and verify HTTP + realtime listener.
        dashboard = run('dashboard', DASH, entrypoint='/bin/sh', args=('/package/dashboard.sh',),
                        env={'DB_HOST': 'postgres', 'DB_PORT': '5432', 'DB_NAME': 'bitblik', 'DB_USER': 'bitblik'},
                        volumes={app_dir / 'data/secrets/db-password': '/secrets/db-password:ro', hooks_copy: '/package:ro'})
        time.sleep(5)
        probe = "fetch('http://127.0.0.1:3001/').then(async r=>{if(!r.ok||!(await r.text()).includes('<html'))process.exit(1)}).catch(()=>process.exit(1))"
        docker('exec', dashboard, 'node', '-e', probe)
        assert 'Realtime listener connected' in docker('logs', dashboard).stdout

        print('PASS: hooks/provision-allod + hooks/coordinator.sh + compiled BitBlik coordinator <-> real Allod ldk-server 0.8.0 (v2 macaroon + pinned TLS + SubscribeEvents + Postgres + dashboard)')
        for line in combined.splitlines():
            if any(k in line for k in ('LDK', 'ldk', 'BOLT12', 'Payment backend', 'node_id', 'Node')):
                print('  [coord]', line)
    except Exception:
        for container in containers:
            logs = docker('logs', '--tail', '60', container, check=False)
            print('=== ' + container + ' ===')
            print(logs.stdout)
            print(logs.stderr)
        raise
    finally:
        for container in reversed(containers):
            docker('rm', '-f', container, check=False)
        docker('network', 'rm', name, check=False)
