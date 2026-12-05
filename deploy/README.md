# Temporary public deployment (EC2, no Docker)

This covers putting `nginx-f1unleashed.conf` in front of a plain
`f1unleashed.sh start` deployment on a Linux EC2 instance: password protection
plus access logging, for a deployment expected to run a few days.

The app itself is unzipped and started the normal way — this only adds an
nginx layer in front of it. Nothing in `f1unleashed.sh` or the app code
changes.

## 1. Install nginx and apache2-utils (for htpasswd)

Amazon Linux 2023 / RHEL-family:

```
sudo dnf install -y nginx httpd-tools
```

Ubuntu/Debian:

```
sudo apt-get update
sudo apt-get install -y nginx apache2-utils
```

## 2. Generate the password file

```
sudo htpasswd -c /etc/nginx/.htpasswd-f1unleashed <username>
```

You'll be prompted for a password. Drop `-c` if the file already exists and
you're adding a second user (it truncates the file otherwise).

## 3. Place the config

```
sudo cp deploy/nginx-f1unleashed.conf /etc/nginx/conf.d/f1unleashed.conf
```

(Or `/etc/nginx/sites-available/` + symlink into `sites-enabled/` on
Debian/Ubuntu, per that distro's nginx layout.)

Check the app's actual listen port before starting nginx — the config assumes
the default (`127.0.0.1:1950`, per `instance.env.example`). If this checkout's
`instance.env` sets a different `PORT`, edit `proxy_pass` in the config to
match.

## 4. Validate and start nginx

```
sudo nginx -t
sudo systemctl enable --now nginx
```

If nginx was already running (e.g. reused from a prior setup), reload instead:

```
sudo nginx -t && sudo systemctl reload nginx
```

## 5. Start the app itself, behind nginx

The app binds to `127.0.0.1:1950` by default (loopback only; nginx is the only
thing that should be reachable from outside). Make sure `HOST` is not set to
`0.0.0.0` in a way that also exposes the app directly on the public interface
if you want auth to be the only way in, and open the EC2 security group to
allow inbound only on port 80 (nginx), not on 1950.

nginx forwards the browser's name for the server to the app (`proxy_set_header
Host $host;` in `nginx-f1unleashed.conf`), and the app refuses any `Host` it
does not know with a `400` whose message names
`F1UNLEASHED_ALLOWED_HOSTS` (the app log also warns once per refused host). Before starting the app, add the
public hostname (and the public IP, if you reach the instance by IP) to
`instance.env`, or every request through nginx gets 400:

```
F1UNLEASHED_ALLOWED_HOSTS=<public hostname or IP>[,<another>]
```

If the instance has no fixed address, update the value whenever the address
changes and restart the app. The same applies to a Docker deployment: pass
`-e F1UNLEASHED_ALLOWED_HOSTS=<public hostname or IP>` to `docker run` and
recreate the container before deploying the image that carries this check.

```
./f1unleashed.sh start
```

## 6. Access logs

```
/var/log/nginx/f1unleashed.access.log   # IP, timestamp, request, status, etc.
/var/log/nginx/f1unleashed.error.log
```

## Notes / tradeoffs

- **Plain HTTP, no TLS.** This app has no existing TLS/cert handling, and
  HTTP Basic Auth sends credentials on every request — over plain HTTP that
  means the password is visible to anything between the browser and the
  server (a network sniffer, the EC2 host's own network fabric is normally
  trusted, but a public HTTP endpoint's not). Acceptable for a few days on
  a URL nobody's publishing widely; for anything longer, put this behind TLS
  (`certbot --nginx` with a real domain, or an AWS ALB doing TLS termination
  in front of the instance).
- **Security group**: only open port 80 publicly; keep 1950 closed to the
  outside world (loopback-only access via nginx's `proxy_pass`).
