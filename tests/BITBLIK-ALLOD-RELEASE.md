# Release BitBlik 0.13.0-umbrel.3 (Allod ldk-server cutover)

Do not merge the store branch before the public registry pin is verified. The
preparation commit intentionally keeps the currently published image and version
until `tests/pin_bitblik_allod_release.py` verifies the pushed GHCR digest.

## 1. Review and publish the source branch and image

The coordinator source is BitBlik revision
`075050f3217555538dc97d556de1b20f417b575a` (based on `0ae85a4`, which already
includes `TAKER_ROUTING_FEE_LIMIT_PERCENT`).
The local branch is `rafftyl/ldk-server-macaroon-auth` in
`C:\Workspace\repos\Decentralized\Nostr\bitblik-routing-fee`. Publish the
reviewed branch to your BitBlik fork, not directly to upstream main. No node
files, secrets or wallet credentials belong in the source repo or image.

In PowerShell, on the build machine, publish the tested local image using a
short-lived classic GitHub token with `write:packages` (paste it only at the
Docker login password prompt):

```powershell
$cfg = (wsl -d Ubuntu -u root -- mktemp -d).Trim()
$local = 'bitblik-coordinator-local:0.13.0-umbrel.3'
$tag = 'ghcr.io/rafftyl/bitblik-coordinator:0.13.0-umbrel.3'
$expected = 'sha256:128ac29a5995916ccd176141e7fab8c62cf04dc7ce87d94ba95bc4e4801c05f7'
if ((wsl -d Ubuntu -u root -- docker image inspect $local --format '{{.Id}}').Trim() -ne $expected) { throw 'Wrong local image' }
try {
    wsl -d Ubuntu -u root -- docker --config $cfg login ghcr.io -u rafftyl
    if ($LASTEXITCODE -ne 0) { throw 'GHCR login failed' }
    wsl -d Ubuntu -u root -- docker tag $local $tag
    if ($LASTEXITCODE -ne 0) { throw 'Tag failed' }
    wsl -d Ubuntu -u root -- docker --config $cfg push $tag
    if ($LASTEXITCODE -ne 0) { throw 'Push failed' }
} finally {
    wsl -d Ubuntu -u root -- docker --config $cfg logout ghcr.io
    wsl -d Ubuntu -u root -- rm -r -- $cfg
}
```

Copy the **manifest digest printed by `docker push`**, not the local image ID.
Verify `ghcr.io/rafftyl/bitblik-coordinator` package visibility is **Public**
so Umbrel can pull anonymously, and revoke the temporary token after pushing.

## 2. Pin and publish the Umbrel package

Run these from the store worktree at
`C:\Workspace\repos\Decentralized\Umbrel\custom-umbrel-app-store\worktrees\bitblik-allod-ldk-server`:

```powershell
$digest = 'sha256:PASTE_THE_PUSH_DIGEST_HERE'
$expected = 'sha256:128ac29a5995916ccd176141e7fab8c62cf04dc7ce87d94ba95bc4e4801c05f7'
$store = '/mnt/c/Workspace/repos/Decentralized/Umbrel/custom-umbrel-app-store/worktrees/bitblik-allod-ldk-server'
wsl -d Ubuntu -u root --cd $store -- python3 tests/pin_bitblik_allod_release.py $digest --expected-image-id $expected
wsl -d Ubuntu -u root --cd $store -- python3 tests/test_bitblik_package.py
wsl -d Ubuntu -u root --cd $store -- python3 tests/smoke_bitblik.py
wsl -d Ubuntu -u root --cd $store -- python3 tests/smoke_bitblik_allod.py
```

Review `git diff`, commit the pin/version/README update, push
`bitblik-allod-ldk-server`, and merge to `master` after maintainer UAT review.

## 3. Cut over the live Umbrel coordinator from LND to Allod (zero data loss)

BitBlik refuses cross-backend reconciliation for in-flight offers/payments. Do
not switch backends until all LND offers, pending intents, and outgoing payment
attempts are finished.

1. SSH into Umbrel and check PostgreSQL for any active/pending LND work:

   ```bash
   sudo docker exec rafftyl-custom-store-bitblik-coordinator_postgres_1 \
     psql -U postgres -d bitblik -c "
       SELECT status, count(*) FROM offers
       WHERE status NOT IN ('takerPaid','expired','cancelled','expiredBlik','expiredSatoshi')
       GROUP BY status;
       SELECT count(*) AS pending_intents FROM pending_offer_intents WHERE status NOT IN ('completed','failed','cancelled','expired');
       SELECT status, count(*) FROM outgoing_payment_attempts WHERE status NOT IN ('succeeded','failed') GROUP BY status;
     "
   ```

   Wait for all counts to be zero before proceeding.

2. Stop **BitBlik Coordinator only** in Umbrel, remove `ENABLED` so the update
   stays safely idle until Allod credentials are configured, and take a complete
   stopped backup of `data/` (PostgreSQL, Nostr identity, secrets, settings):

   ```bash
   APP=/home/umbrel/umbrel/app-data/rafftyl-custom-store-bitblik-coordinator
   sudo rm -f "$APP/data/coordinator/ENABLED"
   sudo sh -c 'umask 077; tar -C "$1" -czf "/root/bitblik-before-allod-$(date +%Y%m%d-%H%M%S).tar.gz" data' sh "$APP"
   ```

3. In Umbrel UI, refresh your community store and click **Update** on **BitBlik
   Coordinator** (`0.13.0-umbrel.3`). Because `ENABLED` is absent, the updated
   coordinator starts idle without touching Nostr or Lightning.

4. Verify Allod's `ldk-server` is running and mint the 7-permission BitBlik
   macaroon:

   ```bash
   sudo bash "$APP/hooks/provision-allod"
   ```

5. Edit `$APP/data/coordinator/settings.env`, add the 4 `LDK_SERVER_*` lines
   printed by `provision-allod` (and remove any `LND_*` lines if present), check
   shell syntax, and re-enable trading:

   ```bash
   sudoedit "$APP/data/coordinator/settings.env"
   sudo sh -n "$APP/data/coordinator/settings.env"
   sudo install -o 1000 -g 1000 -m 600 /dev/null "$APP/data/coordinator/ENABLED"
   ```

6. Restart **BitBlik Coordinator only** in Umbrel and inspect logs + dashboard:

   ```bash
   sudo docker logs --tail 80 rafftyl-custom-store-bitblik-coordinator_coordinator_1
   ```

   Verify:
   - `LDK_SERVER_MACAROON_PATH: /state/ldk-server.macaroon`
   - Connected to LDK Server with your Allod node pubkey (no `UNAUTHENTICATED`,
     `PERMISSION_DENIED`, or TLS errors)
   - Existing trade history and Drakkar Nostr identity remain intact in the
     dashboard and coordinator logs
   - Run a small real test trade (including verifying BOLT11 hold/settle and
     BOLT11/BOLT12 payout)

## 4. Safely verify independence and remove Umbrel's Lightning Node app

1. Stop Umbrel's **Lightning Node** app (without uninstalling yet) and verify
   BitBlik Coordinator stays up and continues operating normally against Allod.
2. Revoke BitBlik's old LND macaroon if desired, then close any remaining LND
   channels and sweep all on-chain LND funds (plus verify you have LND's seed
   backup saved).
3. Uninstall **Lightning Node** in Umbrel. Because `0.13.0-umbrel.3` removed
   `dependencies: [lightning]` and all LND bind mounts, Umbrel allows removing
   Lightning Node cleanly without affecting BitBlik Coordinator.
