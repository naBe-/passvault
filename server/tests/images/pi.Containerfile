# Test stand-in for the Raspberry Pi: Debian with systemd. Server packages are
# pre-installed only to keep test runs fast; install-pi.sh still installs them.
ARG DEBIAN=bookworm
FROM docker.io/library/debian:${DEBIAN}
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      systemd systemd-sysv dbus ca-certificates curl iproute2 procps \
      nginx certbot openssl fcgiwrap git openssh-server wireguard-tools \
 && rm -rf /var/lib/apt/lists/* \
 && systemctl mask getty.target console-getty.service systemd-logind.service \
 && ssh-keygen -A
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
