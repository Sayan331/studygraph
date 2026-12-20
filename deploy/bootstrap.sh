#!/usr/bin/env bash
# bootstrap.sh - turn a brand-new Ubuntu 24.04 server into a StudyGraph server. Safe to run again: every step checks first.
#
# Usage, on the new server, logged in with your SSH key as the normal user (`ubuntu` on an AWS EC2 Ubuntu image), with sudo:
#   sudo bash bootstrap.sh              everything below EXCEPT locking down SSH
#   sudo bash bootstrap.sh harden-ssh   lock down SSH (do this only after the setup works, with a second window open)
#   sudo bash bootstrap.sh reboot-off   stop automatic reboots (before an acceptance run)
#   sudo bash bootstrap.sh reboot-on    allow automatic reboots again, at 03:00 India time
#
# Which user runs the app: the user who typed `sudo` (so `ubuntu` on AWS). If you run it as root directly, a user named `deploy`
# is created instead (the provider's key for root is copied to it). Set DEPLOY_USER=name to choose another.
#
# What the default run does:
#   1. stops at once unless this is x86-64 Ubuntu 24.04 (the packages in requirements.lock are built for that)
#   2. sets the clock zone to India time, so "03:00" below means 03:00 in India
#   3. installs updates, then ufw, fail2ban, unattended-upgrades, git, curl
#   4. makes sure the app user exists and has your SSH key (an existing user such as `ubuntu` is left as it is)
#   5. firewall: allow only SSH (22), HTTP (80) and HTTPS (443); fail2ban watches SSH (the provider's own firewall in front is a second layer)
#   6. automatic security updates, rebooting only when needed and only at 03:00
#   7. Docker from Docker's own package repository, with limited container logs
#   8. a 2 GB swap file as a safety net (this server has 2 GB of RAM), journald capped at 200 MB
#   9. /opt/studygraph with the code (public repo) and an env file with the variable NAMES (you type the values)
#
# It never asks for, prints or stores a secret.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/Sayan331/studygraph.git}"
APP_DIR=/opt/studygraph
DEPLOY_USER="${DEPLOY_USER:-${SUDO_USER:-deploy}}"
[ "$DEPLOY_USER" = "root" ] && DEPLOY_USER=deploy
UNATTENDED_FILE=/etc/apt/apt.conf.d/52studygraph-unattended

say() { echo; echo "== $*"; }
need_root() { [ "$(id -u)" -eq 0 ] || { echo "Run this with sudo: sudo bash bootstrap.sh (you are $(id -un))."; exit 1; }; }

# On AWS EC2, print the instance type and remind about the CPU credit mode (only read from the metadata service; nothing is changed).
report_aws_instance() {
  local token type
  token="$(curl -fsS -m 2 -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' 2>/dev/null)" || return 0
  type="$(curl -fsS -m 2 -H "X-aws-ec2-metadata-token: $token" http://169.254.169.254/latest/meta-data/instance-type 2>/dev/null)" || return 0
  echo "AWS instance type: $type"
  case "$type" in
    t2.*|t3.*|t3a.*|t4g.*)
      echo "NOTE: this is a burstable type. Its CPU credit mode must be STANDARD, not unlimited (unlimited can bill extra when credits run out)."
      echo "      Check in the console: instance -> Actions -> Instance settings -> Change credit specification." ;;
  esac
}

check_machine() {
  say "checking the machine"
  local arch; arch="$(uname -m)"
  if [ "$arch" != "x86_64" ]; then
    echo "STOP: this machine is $arch, not x86_64. The pinned packages were checked only for x86-64. Tell the developer; do not continue."
    exit 1
  fi
  # shellcheck disable=SC1091
  . /etc/os-release
  if [ "${ID:-}" != "ubuntu" ] || [ "${VERSION_ID:-}" != "24.04" ]; then
    echo "STOP: this is ${PRETTY_NAME:-unknown}, not Ubuntu 24.04."
    exit 1
  fi
  echo "x86_64, ${PRETTY_NAME}"
  report_aws_instance
  grep -m1 'model name' /proc/cpuinfo || true
  echo "cores: $(nproc), memory: $(free -m | awk '/^Mem:/ {print $2}') MB, disk free on /: $(df -h --output=avail / | tail -n 1 | tr -d ' ')"
  if [ "$(free -m | awk '/^Mem:/ {print $2}')" -lt 1700 ]; then
    echo "STOP: less than 2 GB of memory. The API, Caddy and the system need about 1.5 GB."
    exit 1
  fi
}

set_timezone() {
  say "time zone: Asia/Kolkata"
  timedatectl set-timezone Asia/Kolkata
  date
}

install_base_packages() {
  say "updates and base packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get -y -q upgrade
  apt-get -y -q install ufw fail2ban unattended-upgrades ca-certificates curl git gnupg
}

create_deploy_user() {
  say "app user: $DEPLOY_USER"
  local ssh_dir
  if id "$DEPLOY_USER" >/dev/null 2>&1; then
    echo "$DEPLOY_USER already exists; its groups and sudo rights are left as they are"
  else
    adduser --disabled-password --gecos "" "$DEPLOY_USER"
    usermod -aG sudo "$DEPLOY_USER"
    # A key-only user has no password, so sudo must not ask for one.
    echo "$DEPLOY_USER ALL=(ALL) NOPASSWD:ALL" > "/etc/sudoers.d/90-$DEPLOY_USER"
    chmod 440 "/etc/sudoers.d/90-$DEPLOY_USER"
    visudo -cf "/etc/sudoers.d/90-$DEPLOY_USER"
  fi
  ssh_dir="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)/.ssh"
  install -d -m 700 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$ssh_dir"
  if [ -s /root/.ssh/authorized_keys ] && [ ! -s "$ssh_dir/authorized_keys" ] && ! grep -q 'login as' /root/.ssh/authorized_keys; then
    install -m 600 -o "$DEPLOY_USER" -g "$DEPLOY_USER" /root/.ssh/authorized_keys "$ssh_dir/authorized_keys"
    echo "copied root's authorized SSH key(s) to $DEPLOY_USER"
  fi
  if [ -s "$ssh_dir/authorized_keys" ]; then
    echo "$DEPLOY_USER has $(grep -c . "$ssh_dir/authorized_keys") authorized key line(s)"
  else
    echo "WARNING: $DEPLOY_USER has no SSH key yet. Add your public key to $ssh_dir/authorized_keys BEFORE running harden-ssh."
  fi
}

setup_firewall() {
  say "firewall (ufw) and fail2ban"
  ufw default deny incoming
  ufw default allow outgoing
  ufw allow 22/tcp
  ufw allow 80/tcp
  ufw allow 443/tcp
  ufw --force enable
  ufw status verbose
  cat > /etc/fail2ban/jail.d/studygraph-sshd.local <<'EOF'
[sshd]
enabled = true
maxretry = 5
findtime = 10m
bantime = 1h
EOF
  systemctl enable --now fail2ban
  systemctl restart fail2ban
  echo "Note: Docker publishes ports 80 and 443 itself and bypasses ufw for them; that is intended. Nothing else is published."
  echo "Also check the provider's own firewall (AWS EC2: the instance's security group) allows only 22, 80 and 443."
}

setup_auto_updates() {
  say "automatic security updates (reboot only if needed, at 03:00)"
  cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
  cat > "$UNATTENDED_FILE" <<'EOF'
Unattended-Upgrade::Remove-Unused-Dependencies "true";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-WithUsers "true";
Unattended-Upgrade::Automatic-Reboot-Time "03:00";
EOF
  systemctl enable --now unattended-upgrades
  grep Automatic-Reboot "$UNATTENDED_FILE"
}

set_reboot() {
  [ -f "$UNATTENDED_FILE" ] || { echo "Run the default bootstrap first ($UNATTENDED_FILE is missing)."; exit 1; }
  sed -i "s/^Unattended-Upgrade::Automatic-Reboot \".*\";/Unattended-Upgrade::Automatic-Reboot \"$1\";/" "$UNATTENDED_FILE"
  grep '^Unattended-Upgrade::Automatic-Reboot "' "$UNATTENDED_FILE"
  if [ -e /var/run/reboot-required ]; then echo "note: a reboot is already pending (/var/run/reboot-required exists)."; fi
  echo "last boot: $(uptime -s)"
}

install_docker() {
  say "Docker (from Docker's own apt repository)"
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    echo "already installed: $(docker --version)"
  else
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    # shellcheck disable=SC1091
    . /etc/os-release
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get -y -q install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  fi
  # Container logs rotate: at most 3 files of 10 MB per container, so a log can never fill the disk.
  cat > /etc/docker/daemon.json <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
EOF
  systemctl enable --now docker
  systemctl restart docker
  usermod -aG docker "$DEPLOY_USER"
  docker --version
  docker compose version
}

setup_swap_and_logs() {
  say "swap file and journald limit"
  if ! grep -q /swapfile <(swapon --show); then
    if [ ! -f /swapfile ]; then
      fallocate -l 2G /swapfile
      chmod 600 /swapfile
      mkswap /swapfile
    fi
    swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
  echo 'vm.swappiness=10' > /etc/sysctl.d/99-studygraph.conf
  sysctl -q --system
  mkdir -p /etc/systemd/journald.conf.d
  printf '[Journal]\nSystemMaxUse=200M\n' > /etc/systemd/journald.conf.d/studygraph.conf
  systemctl restart systemd-journald
  free -m
}

setup_app_dir() {
  say "$APP_DIR: code and env file"
  install -d -m 755 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_DIR"
  if [ ! -d "$APP_DIR/repo/.git" ]; then
    sudo -u "$DEPLOY_USER" git clone "$REPO_URL" "$APP_DIR/repo"
  else
    echo "code already cloned in $APP_DIR/repo"
  fi
  if [ ! -f "$APP_DIR/.env" ]; then
    install -m 600 -o "$DEPLOY_USER" -g "$DEPLOY_USER" "$APP_DIR/repo/deploy/server.env.example" "$APP_DIR/.env"
    echo "created $APP_DIR/.env with the variable names only (mode 600)"
  else
    echo "$APP_DIR/.env already exists; not touched"
  fi
}

harden_ssh() {
  say "locking down SSH"
  local keys
  keys="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)/.ssh/authorized_keys"
  if [ ! -s "$keys" ]; then
    echo "STOP: $keys is empty. Locking down SSH now would lock you out."
    exit 1
  fi
  echo "This will disable root login and password logins; only $DEPLOY_USER may log in, with a key."
  echo "Keep this window open. Is the setup working and do you have your key loaded? (type yes)"
  read -r answer
  [ "$answer" = "yes" ] || { echo "Not changed."; exit 1; }
  # The 10- prefix makes this file win over the provider's own files in the same folder (the first value found is used).
  cat > /etc/ssh/sshd_config.d/10-studygraph.conf <<EOF
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowUsers $DEPLOY_USER
EOF
  sshd -t
  systemctl reload ssh
  echo "effective settings:"
  sshd -T | grep -E '^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication|allowusers) '
  echo "Keep this window open and test a NEW login as $DEPLOY_USER from a second window now. If it fails, fix it from here."
}

main() {
  need_root
  case "${1:-all}" in
    all)
      check_machine
      set_timezone
      install_base_packages
      create_deploy_user
      setup_firewall
      setup_auto_updates
      install_docker
      setup_swap_and_logs
      setup_app_dir
      say "done"
      echo "Next: 1) log out and log in again as $DEPLOY_USER (this picks up the new docker group; without it docker says permission denied)"
      echo "      2) type the secret values into $APP_DIR/.env (nano $APP_DIR/.env)"
      echo "      3) $APP_DIR/repo/deploy/update.sh"
      echo "      4) then: sudo bash $APP_DIR/repo/deploy/bootstrap.sh harden-ssh"
      ;;
    harden-ssh) harden_ssh ;;
    reboot-off) set_reboot false ;;
    reboot-on) set_reboot true ;;
    *) echo "Unknown option '$1'. See the top of this file."; exit 1 ;;
  esac
}

main "$@"
