#!/usr/bin/env bash
# Run as the normal SSH administrator on the VPS; sudo may prompt once.
set -euo pipefail

if [[ $# -ne 1 || $EUID -eq 0 ]]; then
    echo "Usage (as normal VPS user): bash setup_vps.sh PATH_TO_DEPLOY_PUBLIC_KEY" >&2
    exit 2
fi
ssh_user=$(id -un)
[[ $ssh_user =~ ^[a-z_][a-z0-9_-]*$ ]] || exit 2
id 7days >/dev/null
test -d /opt/7dtd/server
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
key_file=$1
ssh-keygen -l -f "$key_file"
read -r key_type key_blob _ < "$key_file"
[[ $key_type == ssh-ed25519 && $key_blob =~ ^[A-Za-z0-9+/=]+$ ]] || {
    echo "Expected a dedicated ed25519 public key" >&2
    exit 2
}
line="restrict,command=\"sudo -n -u 7days /usr/local/sbin/4pedros-release deploy-server\" $key_type $key_blob 4pedros-ci"
install -d -m 0700 "$HOME/.ssh"
touch "$HOME/.ssh/authorized_keys"
chmod 0600 "$HOME/.ssh/authorized_keys"
if grep -Fq "$key_blob" "$HOME/.ssh/authorized_keys" &&
   ! grep -Fxq "$line" "$HOME/.ssh/authorized_keys"; then
    echo "The deployment key already exists with different permissions; use a separate key." >&2
    exit 1
fi

sudo -v
sudo install -o root -g root -m 0755 "$script_dir/release.py" /usr/local/sbin/4pedros-release
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
cat > "$tmp" <<EOF
$ssh_user ALL=(7days) NOPASSWD: /usr/local/sbin/4pedros-release deploy-server
7days ALL=(root) NOPASSWD: /usr/bin/systemctl stop 7dtd.service, /usr/bin/systemctl start 7dtd.service
EOF
sudo visudo -cf "$tmp"
sudo install -o root -g root -m 0440 "$tmp" /etc/sudoers.d/4pedros-deploy
if ! grep -Fxq "$line" "$HOME/.ssh/authorized_keys"; then
    printf '\n%s\n' "$line" >> "$HOME/.ssh/authorized_keys"
fi
echo "Deployment receiver configured. Existing service and mods were not restarted."
