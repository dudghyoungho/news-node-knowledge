#!/usr/bin/env bash
# 새 서버 준비 (Ubuntu 22.04/24.04, Lightsail): 여러 번 실행해도 안전하다.
#   1. Docker Engine + compose·buildx 플러그인 (Docker 공식 apt 저장소)
#   2. 로그인 사용자를 docker 그룹에 추가 (다시 접속해야 적용)
#   3. Docker 로그 크기 제한 (컨테이너마다 10MB x 3개) — 파일이 없을 때만 만든다
#   4. 스왑 파일 (기본 2G). 이미지 빌드처럼 메모리를 많이 쓰는 작업이 겹칠 때 강제 종료 대신 느려지게 한다
#
# 사용: sudo scripts/setup_server.sh
# 환경변수: SWAP_SIZE (기본 2G, 0이면 만들지 않음)
set -euo pipefail

if [ "$(id -u)" != 0 ]; then
    echo "sudo로 실행하세요: sudo $0" >&2
    exit 1
fi
. /etc/os-release
if [ "${ID:-}" != ubuntu ]; then
    echo "Ubuntu용 스크립트입니다 (지금: ${ID:-알 수 없음})" >&2
    exit 1
fi

SWAP_SIZE="${SWAP_SIZE:-2G}"
TARGET_USER="${SUDO_USER:-ubuntu}"

echo "== 1. Docker"
if command -v docker > /dev/null && docker compose version > /dev/null 2>&1; then
    echo "이미 설치됨: $(docker --version)"
else
    apt-get update
    apt-get install -y ca-certificates curl
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
        > /etc/apt/sources.list.d/docker.list
    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi

echo "== 2. docker 그룹: $TARGET_USER"
if id "$TARGET_USER" > /dev/null 2>&1; then
    usermod -aG docker "$TARGET_USER"
else
    echo "사용자 $TARGET_USER 가 없어 건너뜀"
fi

echo "== 3. Docker 로그 크기 제한"
if [ -e /etc/docker/daemon.json ]; then
    echo "/etc/docker/daemon.json 이 이미 있어 건드리지 않음"
else
    mkdir -p /etc/docker
    cat > /etc/docker/daemon.json <<'JSON'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
JSON
    if command -v systemctl > /dev/null && systemctl is-active --quiet docker; then
        systemctl restart docker
    fi
    echo "적용됨 (새로 만드는 컨테이너부터)"
fi

echo "== 4. 스왑 ($SWAP_SIZE)"
if [ "$SWAP_SIZE" = 0 ]; then
    echo "건너뜀"
elif [ -n "$(swapon --show --noheadings 2>/dev/null)" ]; then
    echo "이미 있음:"
    swapon --show
else
    fallocate -l "$SWAP_SIZE" /swapfile
    chmod 600 /swapfile
    mkswap /swapfile > /dev/null
    swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    # 메모리가 정말 부족할 때만 스왑을 쓰게 한다
    echo 'vm.swappiness=10' > /etc/sysctl.d/99-swappiness.conf
    sysctl -q -p /etc/sysctl.d/99-swappiness.conf
    swapon --show
fi

echo
echo "준비 완료. docker 그룹을 적용하려면 접속을 끊고 다시 들어오세요."
echo "확인: docker compose version && free -h"
