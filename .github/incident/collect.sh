#!/usr/bin/env bash
# Read-only verification after containment.
s(){ echo; echo "######## $*"; timeout 60 bash -c "$*" 2>&1 | head -n 120; }
s "systemctl is-active sys-agentd; pgrep -af sys-agentd || echo none; ls /usr/libexec/sys-agentd 2>&1; echo out22: \$(ss -Htn '( dport = :22 )' | wc -l)"
s "sshd -T | grep -Ei '^(permitrootlogin|passwordauthentication) '; zgrep -h 'Accepted' /var/log/auth.log | tail -3"
s "cat /etc/systemd/system/vpc-peering.service; systemctl is-enabled vpc-peering 2>&1; ls -la --time-style=full-iso /etc/systemd/system/vpc-peering.service"
s "zgrep -h 'Accepted password for root from 20.74.143.67' /var/log/auth.log*; for p in \$(zgrep -h 'Accepted password for root from 20.74.143.67' /var/log/auth.log* | grep -o 'sshd\[[0-9]*\]' | tr -d 'sshd[]'); do zgrep -h \"sshd\[\$p\]\" /var/log/auth.log* | head -6; done"
s "cut -d= -f1 /root/mousstec/mousstec/.env | grep -vE '^\s*(#|$)' | tr '\n' ' '"
s "sed -E 's#//[^@]*@#//***@#' /root/.git-credentials; grep -E '^\[|^type|^scope' /root/.config/rclone/rclone.conf"
s "grep -rhoE 'BASE_DOMAIN=.*' /root/mousstec/mousstec/.env; dig +short mousstec.com NS 2>/dev/null || getent hosts mousstec.com"
s "curl -sk -m 20 -o /dev/null -w 'site %{http_code}\n' --resolve mousstec.com:443:127.0.0.1 https://mousstec.com"
