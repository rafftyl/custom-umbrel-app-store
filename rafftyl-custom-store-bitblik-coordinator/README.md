# BitBlik Coordinator for Umbrel — x86-64 preview

Runs the coordinator, PostgreSQL 16 and the upstream monitoring dashboard.
The only browser entry is Umbrel's authenticated app proxy, port **28766**.
No database, coordinator or dashboard backend port is published directly.
No domain or inbound public port is required; the coordinator uses Nostr relays.

## Status and image provenance

This is a local preview, not a published/approved release. Tested in disposable
Docker on x86-64; actual Umbrel UI, live wallet and payment acceptance remain
outstanding. Do not send production funds based solely on the smoke test.

Pinned registry images:
- Coordinator: `ghcr.io/rafftyl/bitblik-coordinator@sha256:23a8085b9754ebd673bf36bfe3a1b8195cae9518df79926ca54787f03a2a4fa9`, custom x64 build at source revision `0ae85a4537bac75b7ff1ab01dfe74b1795160e79` (base `3311c2b`).
- Dashboard and PostgreSQL: unchanged from the initial package; see `docker-compose.yml`.

## 1. Install through your community store

Once this branch has been reviewed and published to your store's main branch,
refresh the existing Rafftyl community store and install **BitBlik Coordinator**.
No Umbrel app dependency is enforced: you can back BitBlik with **Allod**
(`ldk-server`), **Umbrel Lightning Node** (`LND`), or **NWC**.
Open the tile: the monitoring dashboard is behind Umbrel login. Trading is
**disabled**. Before activation, missing coordinator tables can produce dashboard
errors; this is not a successful trading readiness state.

## 2. Configure on the Umbrel host

SSH to Umbrel and run these commands. Default installation root:

	sudo -i
	APP=/home/umbrel/umbrel/app-data/rafftyl-custom-store-bitblik-coordinator
	test -f "$APP/umbrel-app.yml"
	nano "$APP/data/coordinator/settings.env"

Set NAME, amount limits, fees and relays. Configure a real published
TERMS_OF_USAGE_NADDR. This file is trusted shell configuration: quote names
containing spaces and never paste commands from untrusted sources.
Do not put wallet passwords, private keys or tokens in Git or screenshots.
No personal Nostr key is necessary; upstream creates a dedicated key on first
activation in data/coordinator/coordinator_private_key.hex.

## 3. Provision Lightning backend credentials

Configure **exactly one** Lightning backend (`LDK_SERVER_*`, `LND_*`, or
`NWC_URI`) in `data/coordinator/settings.env`. The coordinator startup hook
fails closed if zero or multiple backends are configured.

### Option A: Allod (`ldk-server`, recommended)

This explicit operation calls `ldk-server-cli create-macaroon` inside the
running Allod `ldk-server` container and makes NO payment. The minted v2
macaroon grants only the 7 least-privilege permissions required by BitBlik
(`node:read`, `invoices:create`, `payments:claim`, `payments:send`,
`payments:read`, `utilities:read`, `events:read`). It cannot send on-chain
funds, manage channels or peers, sign arbitrary messages, or manage macaroons.
It still has significant Lightning spending authority: amount limits are app
policy, NOT cryptographic wallet limits. The app never mounts Allod's admin
macaroon, wallet database, or Docker socket.

	bash "$APP/hooks/provision-allod"

Provisioning refuses to overwrite an existing `ldk-server.macaroon`. It saves
only the newly minted token (`data/coordinator/ldk-server.macaroon`), its
revocation metadata (`data/coordinator/ldk-macaroon-id`), and Allod's TLS
certificate (`data/coordinator/ldk-tls.crt`), then prints the exact
`LDK_SERVER_*` lines to add to `data/coordinator/settings.env`:

```sh
LDK_SERVER_HOST=allod_ldk-server_1
LDK_SERVER_PORT=3536
LDK_SERVER_CERT_PATH=/state/ldk-tls.crt
LDK_SERVER_MACAROON_PATH=/state/ldk-server.macaroon
```

### Option B: Umbrel Lightning Node (LND)

This explicit operation calls LND `bakemacaroon` and makes NO payment. The
token permits `GetInfo`, invoice lookup/decode, hold invoice
creation/subscription/settlement/cancellation, Lightning payment sending and
payment tracking. It cannot open/close channels or send on-chain funds.

	bash "$APP/hooks/provision-lnd" mainnet

Use the actual Lightning network instead of `mainnet` if appropriate.
Provisioning copies only the newly baked macaroon and LND's TLS certificate
into `data/coordinator/` and prints the `LND_*` lines to add to
`data/coordinator/settings.env`.

## 4. Explicitly enable trading

Only do this after reviewing terms, fees, liquidity and the spending authority:

	sh -n "$APP/data/coordinator/settings.env"
	install -o 1000 -g 1000 -m 600 /dev/null "$APP/data/coordinator/ENABLED"

Then restart **BitBlik Coordinator only** using Umbrel's app menu. Do not
restart Allod, LND, or Bitcoin. Open the dashboard and verify coordinator
startup, database and relay connectivity. Inspect app logs locally if needed;
never publish key files. Use the coordinator's public key in BitBlik to
identify your coordinator.

## Migrating an existing LND coordinator to Allod

BitBlik records the payment backend (`lnd` vs `ldk-server`) on pending offers
and outgoing payment attempts and refuses cross-backend reconciliation. Never
switch backends while any offer, intent, or payment attempt is in flight:

1. Verify zero active/pending offers, pending offer intents, or unresolved
   outgoing payment attempts in PostgreSQL.
2. Stop **BitBlik Coordinator only** in Umbrel, remove
   `$APP/data/coordinator/ENABLED`, and take a full stopped backup of `$APP/data`.
3. Update BitBlik Coordinator in Umbrel to `0.13.0-umbrel.3` (it stays safely
   idle while `ENABLED` is absent).
4. Run `bash "$APP/hooks/provision-allod"` and add the printed `LDK_SERVER_*`
   lines to `$APP/data/coordinator/settings.env` (removing any `LND_*` lines).
5. Check syntax (`sh -n "$APP/data/coordinator/settings.env"`), recreate
   `$APP/data/coordinator/ENABLED`, and restart **BitBlik Coordinator only**.
6. Verify startup logs show `ldk-server` connected and test a small trade before
   stopping or uninstalling Umbrel's Lightning Node app.

## Routing fee ceiling (0.13.0-umbrel.2 and later)

The coordinator routing budget is separate from `TAKER_FEE`. To override the
budget, edit the existing `data/coordinator/settings.env` on Umbrel and add:

```sh
TAKER_ROUTING_FEE_LIMIT_PERCENT=0.30
```

Check the shell syntax with `sh -n settings.env` from that directory and
restart **BitBlik Coordinator only** from Umbrel. `0.30` means 0.30% of the
net taker payout, rounded up to whole sats, with a 10-sat floor. Accepted
values are 0.01 through 100 with at most two decimal places. An unset or blank
setting keeps the old ceiling: 20% of the taker fee, rounded up, minimum 10
sats. This budget does not change the taker's fee or net payout.

Previously saved attempts keep their original routing budget. Never retry a
pending, unknown, or already paid attempt. A definitively failed and unpaid
BOLT11 payout can use the new limit when the taker submits a fresh invoice for
the exact net payout on the existing offer. Do not delete or edit payment rows.

## 5. Disable and recovery

Removing `ENABLED` only takes effect on the next coordinator restart; it does
not stop an already running worker. Stop the app through Umbrel first, then:

	rm -f "$APP/data/coordinator/ENABLED"

Restart leaves the coordinator idle. Pausing with in-flight trades can prevent
timely settlement: drain/reconcile first whenever possible. Preserve the original
wallet and all payment records. A timeout or unknown payment is NOT permission
to send another payment. Never run two coordinator copies against this database.

To revoke an Allod `ldk-server` credential, read the ID from
`data/coordinator/ldk-macaroon-id` and run inside the Allod `ldk-server`
container:

	docker exec --user 1000:1000 allod_ldk-server_1 ldk-server-cli \
	  -c /data/config.toml -b 127.0.0.1:3536 revoke-macaroon <ID>

To revoke an LND credential, read `data/coordinator/macaroon-root-key-id` and
use LND's `lncli deletemacaroonid` for that exact ID inside the LND container.
This revokes ALL macaroons using that root ID. Do not delete arbitrary IDs.

## Backup and updates

Stop the app before filesystem backups; copy the entire app data directory,
including PostgreSQL, secrets, settings and coordinator identity, as one
consistent set. Also retain your Lightning wallet's own independent
recovery/backups (Allod seed/backup or LND seed/SCB). A coordinator backup is
not a Lightning wallet backup.

Do not uninstall or erase data to resolve a pending payment. Restore the
matching coordinator identity/database/secrets together; do not restore an old
financial snapshot and allow automatic execution without reconciling against
the wallet. Application upgrades may migrate database schema. Take a stopped
backup first; old binaries may not safely read a migrated DB. No downgrade
promise is made.

The dashboard has its own DB-owning app role (not PostgreSQL superuser);
upstream creates realtime notification functions/triggers. It is a monitoring
dashboard, not a read-only SQL credential, setup wizard or dispute adjudication
console. Keep Umbrel app-proxy authentication enabled and do not publish its
backend.

## Tests

From the store repository in Linux, with Python 3, PyYAML, Bash and Docker Compose:

	python3 tests/test_bitblik_package.py
	python3 tests/smoke_bitblik.py
	python3 tests/smoke_bitblik_allod.py

The smoke tests use uniquely named containers, an internal Docker network and
synthetic database credentials. No live Umbrel node, real keys, published Nostr
events or real payments are involved. Run as a disposable test user with
permission to chown fixture directories to UID 1000 (the local test used root
in WSL).
