"""Read-only validation plus disposable Docker integration; never uses a wallet."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'rafftyl-custom-store-bitblik-coordinator'
COMPOSE = yaml.safe_load((APP / 'docker-compose.yml').read_text(encoding='utf-8'))
MANIFEST = yaml.safe_load((APP / 'umbrel-app.yml').read_text(encoding='utf-8'))


class PackageTests(unittest.TestCase):
    def test_shell_syntax(self):
        for path in sorted((APP / 'hooks').iterdir()):
            subprocess.run(['bash', '-n', str(path)], check=True)
            if path.suffix == '.sh':
                subprocess.run(['sh', '-n', str(path)], check=True)

    def test_manifest_has_no_lightning_dependency(self):
        self.assertEqual(MANIFEST.get('dependencies'), [])

    def test_security_boundaries(self):
        services = COMPOSE['services']
        self.assertEqual(services['app_proxy']['environment']['PROXY_AUTH_ADD'], 'true')
        for name in ('postgres', 'coordinator', 'dashboard'):
            self.assertNotIn('ports', services[name])
            self.assertIn('@sha256:', services[name]['image'])
            self.assertNotIn('privileged', services[name])
        coordinator = json.dumps(services['coordinator'])
        self.assertNotIn('admin.macaroon', coordinator)
        self.assertNotIn('docker.sock', coordinator)
        self.assertNotIn('APP_LIGHTNING_NODE_', coordinator)
        self.assertNotIn('/lnd/tls.cert', coordinator)
        self.assertEqual(services['coordinator']['working_dir'], '/state')
        self.assertNotIn('NOSTR_PRIVATE_KEY', coordinator)

    def test_compose_renders_without_lightning_env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('APP_LIGHTNING_NODE_')}
        env['APP_DATA_DIR'] = '/tmp/bitblik-test'
        with tempfile.TemporaryDirectory() as tmp:
            overlay = Path(tmp) / 'umbrel-proxy.yml'
            overlay.write_text('services:\n  app_proxy:\n    image: synthetic-umbrel-proxy:fixture\n',
                               encoding='utf-8')
            subprocess.run(['docker', 'compose', '-f', str(APP / 'docker-compose.yml'),
                            '-f', str(overlay), 'config', '--quiet'], env=env, check=True)

    def test_preparation_idempotent_and_fail_closed(self):
        with tempfile.TemporaryDirectory(prefix='bitblik-prep-') as tmp:
            data = Path(tmp)
            for name in ('coordinator', 'secrets', 'postgres'):
                folder = data / 'data' / name
                folder.mkdir(parents=True)
                os.chown(folder, 1000, 1000)
            env = dict(os.environ, APP_DATA_DIR=tmp)
            command = ['bash', str(APP / 'hooks/pre-start')]
            subprocess.run(command, env=env, check=True)
            secret = data / 'data/secrets/db-password'
            before = secret.read_bytes()
            subprocess.run(command, env=env, check=True)
            self.assertEqual(before, secret.read_bytes())
            self.assertEqual(secret.stat().st_mode & 0o777, 0o600)
            self.assertFalse((data / 'data/coordinator/ENABLED').exists())
            (data / 'data/postgres/PG_VERSION').write_text('16', encoding='utf-8')
            secret.unlink()
            self.assertNotEqual(subprocess.run(command, env=env, capture_output=True).returncode, 0)
            self.assertFalse(secret.exists())

    def test_coordinator_hook_backend_validation(self):
        """Verify hooks/coordinator.sh fails closed on missing/ambiguous/broken backend config."""
        alpine_image = COMPOSE['services']['postgres']['image']
        cases = [
            (
                'no backend configured',
                'TERMS_OF_USAGE_NADDR=naddr1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq\n',
                'No payment backend configured',
            ),
            (
                'multiple backends configured',
                'TERMS_OF_USAGE_NADDR=naddr1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq\n'
                'LDK_SERVER_HOST=allod_ldk-server_1\n'
                'LND_HOST=lightning_lnd_1\n',
                'Multiple payment backends configured',
            ),
            (
                'ldk missing cert file',
                'TERMS_OF_USAGE_NADDR=naddr1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq\n'
                'LDK_SERVER_HOST=allod_ldk-server_1\n'
                'LDK_SERVER_CERT_PATH=/state/missing.crt\n'
                'LDK_SERVER_MACAROON_PATH=/state/ldk-server.macaroon\n',
                'Missing ldk-server TLS certificate',
            ),
            (
                'ldk mutually exclusive credentials',
                'TERMS_OF_USAGE_NADDR=naddr1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq\n'
                'LDK_SERVER_HOST=allod_ldk-server_1\n'
                'LDK_SERVER_CERT_PATH=/state/ldk-tls.crt\n'
                'LDK_SERVER_MACAROON_PATH=/state/ldk-server.macaroon\n'
                'LDK_SERVER_API_KEY=legacy\n',
                'Configure exactly one of LDK_SERVER_MACAROON_PATH',
            ),
            (
                'ldk missing macaroon file',
                'TERMS_OF_USAGE_NADDR=naddr1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq\n'
                'LDK_SERVER_HOST=allod_ldk-server_1\n'
                'LDK_SERVER_CERT_PATH=/state/ldk-tls.crt\n'
                'LDK_SERVER_MACAROON_PATH=/state/missing.macaroon\n',
                'Missing ldk-server macaroon',
            ),
            (
                'lnd missing cert file',
                'TERMS_OF_USAGE_NADDR=naddr1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq\n'
                'LND_HOST=lightning_lnd_1\n'
                'LND_PORT=10009\n'
                'LND_CERT_PATH=/state/missing-lnd.crt\n'
                'LND_MACAROON_PATH=/state/coordinator.macaroon\n',
                'Missing LND TLS certificate',
            ),
            (
                'invalid nwc uri',
                'TERMS_OF_USAGE_NADDR=naddr1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq\n'
                'NWC_URI=https://example.invalid\n',
                'Invalid NWC_URI',
            ),
        ]
        with tempfile.TemporaryDirectory(prefix='bitblik-hook-') as tmp:
            state = Path(tmp) / 'state'
            state.mkdir()
            (state / 'ENABLED').write_text('', encoding='utf-8')
            (state / 'ldk-tls.crt').write_text('-----BEGIN CERTIFICATE-----\nFAKE\n', encoding='utf-8')
            (state / 'ldk-server.macaroon').write_text('0201\n', encoding='utf-8')
            (state / 'coordinator.macaroon').write_text('fake', encoding='utf-8')
            for label, settings, expected_err in cases:
                with self.subTest(case=label):
                    (state / 'settings.env').write_text(settings, encoding='utf-8')
                    res = subprocess.run(
                        ['docker', 'run', '--rm', '--entrypoint', '/bin/sh',
                         '-v', f'{state}:/state',
                         '-v', f'{APP / "hooks"}:/package:ro',
                         alpine_image, '/package/coordinator.sh'],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertNotEqual(res.returncode, 0, msg=f'Expected failure for {label}')
                    self.assertIn(expected_err, res.stderr, msg=f'Unexpected stderr for {label}: {res.stderr}')


if __name__ == '__main__':
    unittest.main()
