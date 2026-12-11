#!/usr/bin/env bash
# تثبيت gettext (msgfmt) على رانرات GitHub.
# 🐛 [FIX]: بعض رانرات ubuntu-26.04 بتطلع من غير مصادر أرشيف أوبونتو خالص
# (apt-get update بيجيب مستودع مايكروسوفت بس)، فـ apt بيقول
# "Package 'gettext' has no installation candidate" وشارد اختبارات بيقع ومعاه الـ CI كله.
# الحل: لو مالقاش الباكدج، نضيف مصادر أوبونتو الرسمية ونحاول تاني.
set -euo pipefail

if command -v msgfmt >/dev/null 2>&1; then
  echo "msgfmt موجود: $(msgfmt --version | head -1)"
  exit 0
fi

install_gettext() {
  sudo apt-get update -o Acquire::Retries=3
  sudo apt-get install -y --no-install-recommends gettext
}

if install_gettext; then
  exit 0
fi

echo "::warning::الرانر ده مالوش مصادر أرشيف أوبونتو — هضيفها وأحاول تاني"
. /etc/os-release
CODENAME="${VERSION_CODENAME:-$(lsb_release -cs)}"
sudo tee /etc/apt/sources.list.d/ci-ubuntu-fallback.sources >/dev/null <<SRC
Types: deb
URIs: http://archive.ubuntu.com/ubuntu
Suites: ${CODENAME} ${CODENAME}-updates
Components: main universe
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: http://security.ubuntu.com/ubuntu
Suites: ${CODENAME}-security
Components: main universe
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
SRC
install_gettext
msgfmt --version | head -1
