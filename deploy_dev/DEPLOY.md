# Conjure Auto-Deploy Setup

Pushes to the `production` branch automatically deploy to the EC2 instance via a GitHub webhook.

## How It Works

1. You merge `main` into `production` and push
2. GitHub sends a POST to `https://demo.envisiondata.com/deploy`
3. The ALB routes it to Conjure like any other request
4. Conjure verifies the GitHub signature, then runs `deploy.sh`
5. `deploy.sh` pulls the latest code, installs dependencies, and restarts Conjure

The deploy endpoint is built into Conjure itself (`/deploy` in main.py), so no separate webhook service or extra ports are needed.

## Server Setup (one-time)

### 1. Create the production branch (from your dev machine)

```bash
git checkout main
git checkout -b production
git push -u origin production
```

### 2. Switch the EC2 instance to the production branch

```bash
cd /opt/conjure
git fetch origin
git checkout production
```

### 3. Set environment variables

Add these to your Conjure service's environment (in the systemd unit file or `.env`):

```
DEPLOY_SECRET=your-strong-random-secret-here
DEPLOY_BRANCH=production
```

Then restart Conjure so it picks them up:

```bash
sudo systemctl restart conjure
```

### 4. Configure the GitHub webhook

1. Go to your repo on GitHub > Settings > Webhooks > Add webhook
2. **Payload URL**: `https://demo.envisiondata.com/deploy`
3. **Content type**: `application/json`
4. **Secret**: The same string you put in `DEPLOY_SECRET`
5. **SSL verification**: Enable
6. **Events**: Just the `push` event
7. Save

### 5. Test it

Push a commit to `production` and check the Conjure service logs:

```bash
sudo journalctl -u conjure -f
```

## Deploying

From your dev machine:

```bash
git checkout production
git merge main
git push
```

Conjure restarts automatically within seconds.

## Troubleshooting

```bash
# Check Conjure service status
sudo systemctl status conjure

# View recent logs
sudo journalctl -u conjure --since "10 min ago"

# Test the endpoint manually (without signature — only works if DEPLOY_SECRET is unset)
curl -X POST https://demo.envisiondata.com/deploy -H "Content-Type: application/json" -d '{"ref":"refs/heads/production"}'
```
testiclees.