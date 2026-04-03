# Conjure Auto-Deploy Setup

Pushes to the `production` branch automatically deploy to the EC2 instance via a GitHub webhook.

## How It Works

1. You merge `main` into `production` and push
2. GitHub sends a POST to your EC2 instance on port 9000
3. The webhook listener verifies the signature, then runs `deploy.sh`
4. `deploy.sh` pulls the latest code, installs dependencies, and restarts Conjure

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

### 3. Allow passwordless restart of Conjure (if needed)

Test whether your EC2 user can already restart without a prompt:

```bash
sudo systemctl restart conjure
```

If that works without asking for a password, skip this step. Otherwise, run `sudo visudo` and add this line (replace `ubuntu` with your EC2 user):

```
ubuntu ALL=(ALL) NOPASSWD: /usr/bin/systemctl restart conjure
```

### 4. Install the webhook service

```bash
# Copy the service file
sudo cp /opt/conjure/deploy_dev/conjure-deploy.service /etc/systemd/system/

# Edit the service to set your real secret
sudo vim /etc/systemd/system/conjure-deploy.service
# Change DEPLOY_SECRET=changeme to a strong random string

# Enable and start
sudo systemctl daemon-reload
sudo systemctl enable conjure-deploy
sudo systemctl start conjure-deploy

# Verify it's running
sudo systemctl status conjure-deploy
```

### 5. Open port 9000

In your EC2 security group, add an inbound rule:
- **Type**: Custom TCP
- **Port**: 9000
- **Source**: `140.82.112.0/20` and `143.55.64.0/20` (GitHub webhook IPs)

You can find the current GitHub webhook IP ranges at:
https://api.github.com/meta (look under the `hooks` key)

### 6. Configure the GitHub webhook

1. Go to your repo on GitHub > Settings > Webhooks > Add webhook
2. **Payload URL**: `http://your-ec2-ip:9000/deploy`
3. **Content type**: `application/json`
4. **Secret**: The same string you put in `DEPLOY_SECRET`
5. **Events**: Just the `push` event
6. Save

### 7. Test it

Push a commit to `production` and check the webhook service logs:

```bash
sudo journalctl -u conjure-deploy -f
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
# Check webhook listener status
sudo systemctl status conjure-deploy

# View webhook logs
sudo journalctl -u conjure-deploy --since "10 min ago"

# Test manually
curl -X POST http://localhost:9000/deploy -H "Content-Type: application/json" -d '{"ref":"refs/heads/production"}'
# (only works if DEPLOY_SECRET is unset; otherwise you need a valid signature)

# Check Conjure service after deploy
sudo systemctl status conjure
```
testing