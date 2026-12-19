#!/usr/bin/env bash
# Containment (approved by the owner): stop the SSH brute-force malware, block outbound SSH,
# turn off SSH password login. Evidence is kept in /root/incident-2026-12-19 (not deleted).
s(){ echo; echo "######## $*"; timeout 90 bash -c "$*" 2>&1 | head -n 200; }
E=/root/incident-2026-12-19
s "mkdir -p $E && chmod 700 $E && echo ok"
# 1) block new outbound SSH right away (IPv4 + IPv6), ports 22 and 2222
s "for t in iptables ip6tables; do for p in 22 2222; do \$t -C OUTPUT -p tcp --dport \$p -m conntrack --ctstate NEW -j REJECT 2>/dev/null || \$t -I OUTPUT 1 -p tcp --dport \$p -m conntrack --ctstate NEW -j REJECT; done; done; iptables -S OUTPUT; ip6tables -S OUTPUT"
# 2) evidence before stopping
s "cp -a /etc/systemd/system/sys-agentd.service $E/; journalctl -u sys-agentd --no-pager -o short-iso > $E/sys-agentd.journal.txt; cp -a /var/log/auth.log* $E/; last -F -i > $E/last.txt; ps auxf > $E/ps.txt; ss -tunap > $E/ss.txt; echo saved; ls -la $E | head"
# 3) stop + disable the malware service, kill leftovers, quarantine files
s "systemctl stop sys-agentd; systemctl disable sys-agentd; pkill -9 -f /usr/libexec/sys-agentd; sleep 2; pgrep -af sys-agentd || echo no-process-left"
s "mv /usr/libexec/sys-agentd $E/sys-agentd-files && chmod -R a-x $E/sys-agentd-files && rm -f /etc/systemd/system/sys-agentd.service /etc/systemd/system/multi-user.target.wants/sys-agentd.service && systemctl daemon-reload && systemctl mask sys-agentd && systemctl status sys-agentd --no-pager | head -3"
# 4) SSH: keys only, no password login
s "printf '# Added 2026-12-19 after compromise: keys only\nPasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin prohibit-password\n' > /etc/ssh/sshd_config.d/00-hardening.conf && sshd -t && systemctl reload ssh && sleep 1 && sshd -T | grep -Ei '^(permitrootlogin|passwordauthentication|kbdinteractiveauthentication|pubkeyauthentication) '"
# 5) more checks for other persistence (read-only)
s "for f in /etc/systemd/system/*.service /etc/systemd/system/*/*.service; do [ -L \"\$f\" ] && continue; dpkg -S \"\$f\" >/dev/null 2>&1 || echo NOT-FROM-PACKAGE: \$f; done"
s "find / -xdev -newermt 2026-10-03 ! -newermt 2026-10-04 -type f \( -path /proc -prune -o -path /var/lib/docker -prune -o -path /root/mousstec -prune -o -path /var/log -prune -o -print \) 2>/dev/null | grep -vE '^/(var/lib/(apt|dpkg|containerd)|usr/share|var/cache)' | head -60"
s "lsmod | awk '{print \$1}' | sort | tr '\n' ' '"
s "zgrep -h 'Accepted password' /var/log/auth.log* | awk '{print \$9}' | sort | uniq -c | sort -rn"
s "zgrep -h '20.74.143.67' /var/log/auth.log* | grep -vE 'Failed|Invalid|invalid|Disconnected from invalid|Connection closed by invalid|authentication failure|Received disconnect from 20.74.143.67 port [0-9]+:11: Bye Bye \[preauth\]' | head -20"
s "ls -la --time-style=full-iso /root/.git-credentials /root/.config/rclone/rclone.conf 2>&1"
# 6) after: is the attack stopped? is the site fine?
s "sleep 20; echo outbound-ssh-established: \$(ss -Htn state established '( dport = :22 )' | wc -l); echo syn-sent: \$(ss -Htn state syn-sent '( dport = :22 )' | wc -l); free -m | head -2"
s "curl -sk -m 20 -o /dev/null -w 'mousstec.com %{http_code}\n' --resolve mousstec.com:443:127.0.0.1 https://mousstec.com; docker ps --format '{{.Names}} {{.Status}}'"
