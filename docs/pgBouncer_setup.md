# pgBouncer setup on the EC2 box
## 1. Install:


sudo apt update && sudo apt install -y pgbouncer
## 2. Get the conjure_app password from SSM (you'll paste it into userlist.txt):


aws ssm get-parameter --name /conjure/db/demo/password --with-decryption --query Parameter.Value --output text
(All four tenants in your tenants.json use the same conjure_app user — verify the password is the same across /conjure/db/localhost/password, /conjure/db/demo/password, /conjure/db/envisiondata/password. If they differ, pgBouncer userlist needs one entry per user, but here it's one user.)

## 3. Edit /etc/pgbouncer/pgbouncer.ini:


[databases]
* = host=conjure.db.internal port=5432

[pgbouncer]
listen_addr = 127.0.0.1
listen_port = 6432
auth_type = scram-sha-256
auth_file = /etc/pgbouncer/userlist.txt
pool_mode = transaction
max_client_conn = 1000
default_pool_size = 20
reserve_pool_size = 5
reserve_pool_timeout = 3
server_tls_sslmode = require
ignore_startup_parameters = extra_float_digits
The wildcard * in [databases] forwards any database name asyncpg requests to the same RDS host, so you don't have to enumerate conjure_dev, conjure_demo, etc. server_tls_sslmode = require keeps RDS happy on the upstream side.

## 4. Edit /etc/pgbouncer/userlist.txt:


"conjure_app" "PASTE_PASSWORD_FROM_SSM_HERE"
(Plain password is fine; pgBouncer hashes it for SCRAM auth automatically. Make sure the file is owned by postgres:postgres and chmod 600.)

## 5. Start it:


sudo systemctl enable --now pgbouncer
sudo systemctl status pgbouncer
## 6. Set the env var for conjure. Wherever your systemd unit lives (probably /etc/systemd/system/conjure.service), add to the [Service] section:


Environment=PGBOUNCER_HOST=127.0.0.1
Environment=PGBOUNCER_PORT=6432
Then:


sudo systemctl daemon-reload
sudo systemctl restart conjure
## 7. Verify by tailing pgBouncer's log (/var/log/postgresql/pgbouncer.log) and watching SHOW POOLS; from psql -h 127.0.0.1 -p 6432 -U conjure_app pgbouncer.

Local dev is unaffected — without PGBOUNCER_HOST set, asyncpg connects directly to conjure.db.internal as before.