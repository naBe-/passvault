# Test stand-in for the VPS: the Pi test image (Debian + systemd + wireguard-tools)
# plus python3 for a throwaway "busy port" listener. Its packaged Caddy, enabled by
# default and listening on 80/443, plays the VPS's existing reverse proxy (the Pi
# image's nginx is disabled here, so Caddy owns those ports).
ARG DEBIAN=bookworm
FROM localhost/passvault-test-pi:${DEBIAN}
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-minimal caddy \
 && rm -rf /var/lib/apt/lists/* \
 && systemctl disable nginx
