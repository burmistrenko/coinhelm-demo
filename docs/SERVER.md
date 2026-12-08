# Running the demo server

How the public demo is run day to day: update it, read its logs, move it to another
address, and remove everything from AWS when it is no longer needed. Setup from scratch
is in the README section [Deploy the demo](../README.md#deploy-the-demo).

## What runs where

- **AWS EC2**, region `eu-north-1`: one `t4g.small` instance (ARM, Ubuntu), a 16 GB disk,
  an Elastic IP (a fixed public address) and a security group: SSH from one home address,
  80 and 443 from anywhere. Every resource carries the tag `project=coinhelm`.
- **On the instance**: the repository in `~/coinhelm-demo`; `deploy/server` holds the
  compose file and the generated, git-ignored `.env`, `config.toml` and `secrets/`.
  Three containers: `db` (PostgreSQL), `app` (image from GHCR) and `caddy` (HTTPS).
- **DNS**: an A record `demo` → the Elastic IP, at the domain registrar.

The commands below assume an SSH alias `coinhelm` in `~/.ssh/config` and an AWS CLI
profile `coinhelm`:

```bash
export AWS_PROFILE=coinhelm AWS_REGION=eu-north-1
```

## Update to a new version

CI publishes a new image after every push to `main`. Wait until the run on the **Actions**
tab of the repository is green: until then `docker compose pull` still gets the previous
image. Then, on the server:

```bash
ssh coinhelm
cd ~/coinhelm-demo/deploy/server
git pull                 # compose file, Caddyfile, config example
docker compose pull      # new application image
docker compose up -d     # recreates only the containers whose image or settings changed
```

After a change to `Caddyfile`, check it first, then restart Caddy:

```bash
docker run --rm -v "$PWD/Caddyfile:/etc/caddy/Caddyfile:ro" -e SITE_ADDRESS=example.com \
  caddy:2 caddy validate --config /etc/caddy/Caddyfile
docker compose up -d --force-recreate caddy
```

**Roll back** to an earlier build: every image is also tagged `sha-<commit>`. Put
`COINHELM_TAG=sha-<commit>` into `.env` and run `docker compose up -d`. Remove the line to
return to `latest`.

## Look at what is happening

```bash
docker compose ps                        # containers, state, health
docker compose logs -f app               # follow the application log (Ctrl+C to stop)
docker compose logs --since 1h caddy     # requests and certificate renewals, last hour
docker compose logs --tail 100 db        # last 100 lines of the database log
docker stats --no-stream                 # CPU and memory per container
df -h /                                  # free disk space
```

From any computer:

```bash
curl -sI https://demo.coinhelm.pro | head -5   # expect HTTP/2 200 and strict-transport-security
```

Old images accumulate after updates. Remove the ones no container uses:

```bash
docker image prune -f
```

## Routine changes

**Another domain.** Point the new name's A record at the Elastic IP and wait until
`dig +short <name>` returns it. Then set `SITE_ADDRESS=<name>` in `.env` and run
`docker compose up -d --force-recreate caddy`; Caddy obtains the certificate on start.
Certificates renew automatically.

**Home address changed** and SSH times out. Replace the SSH rule with the new address:

```bash
SG=$(aws ec2 describe-security-groups --filters Name=tag:project,Values=coinhelm \
  --query 'SecurityGroups[0].GroupId' --output text)
OLD=$(aws ec2 describe-security-groups --group-ids "$SG" \
  --query 'SecurityGroups[0].IpPermissions[?FromPort==`22`].IpRanges[0].CidrIp' --output text)
NEW="$(curl -s https://checkip.amazonaws.com)/32"
aws ec2 revoke-security-group-ingress    --group-id "$SG" --protocol tcp --port 22 --cidr "$OLD"
aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port 22 --cidr "$NEW"
```

**Restart the server.** `sudo reboot`. Docker starts on boot and the containers come back
by themselves (`restart: unless-stopped`).

## Cost

About $0.0172 per hour for the instance and $0.005 per hour for the public IPv4 address,
roughly $17.5 a month in total. The AWS console shows spending and remaining credits under
**Billing and Cost Management**. A stopped instance still pays for its disk and for the
Elastic IP.

## Remove everything from AWS

This deletes the demo and its database for good. Run from your computer, in this order:
the security group and the address can only be removed once the instance is gone.

```bash
export AWS_PROFILE=coinhelm AWS_REGION=eu-north-1
TAG=Name=tag:project,Values=coinhelm

# 1. Instance. Its disk is deleted together with it.
ID=$(aws ec2 describe-instances --filters "$TAG" Name=instance-state-name,Values=running,stopped \
  --query 'Reservations[].Instances[].InstanceId' --output text)
aws ec2 terminate-instances --instance-ids $ID
aws ec2 wait instance-terminated --instance-ids $ID

# 2. Elastic IP. Not released automatically, and charged while it is kept.
ALLOC=$(aws ec2 describe-addresses --filters "$TAG" --query 'Addresses[0].AllocationId' --output text)
aws ec2 release-address --allocation-id "$ALLOC"

# 3. Security group and SSH key pair.
aws ec2 delete-security-group --group-id \
  "$(aws ec2 describe-security-groups --filters "$TAG" --query 'SecurityGroups[0].GroupId' --output text)"
aws ec2 delete-key-pair --key-pair-id \
  "$(aws ec2 describe-key-pairs --filters "$TAG" --query 'KeyPairs[0].KeyPairId' --output text)"

# 4. Nothing left with the tag:
aws resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=coinhelm \
  --query 'ResourceTagMappingList[].ResourceARN'
```

The last command should print `[]`. Terminated instances stay visible in the console for
about an hour; that is normal. Finally remove the `demo` A record at the registrar, the
`coinhelm` entry in `~/.ssh/config`, and, if wanted, the image package on GitHub.
