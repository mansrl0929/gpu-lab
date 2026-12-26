#!/usr/bin/env python3
"""NAS 맨 위 폴더별 크기를 재서 포털 저장공간 화면에 넘깁니다.

    python3 scripts/nas_folders.py /mnt/nas-jdh            # Aurora, munkiyeong cron으로 매일 밤
    python3 scripts/nas_folders.py /mnt/nas-jdh --no-copy  # 결과 JSON만 출력

읽기만 합니다. 네트워크 공유라 전체를 훑는 데 30분 넘게 걸리므로 수집기(30분 주기)와 따로 돕니다.
결과는 포털 컨테이너의 /app/data/nas_folders.json(데이터 볼륨)에 들어갑니다.
NAS 연결이 끊겨 있으면(Host is down 등) 기다렸다가 다시 재고, 끝내 안 되면 이전 결과를 그대로 둡니다.
"""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# du가 이런 오류를 내면 권한 문제가 아니라 연결이 끊긴 것이라 합계를 믿을 수 없습니다.
NETWORK_ERRORS = ('Host is down', 'Input/output error', 'Stale file handle', 'No route to host',
                  'Connection timed out', 'Resource temporarily unavailable', 'No such device')


class NasUnavailable(Exception):
    pass


def log(message):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), message, flush=True)


def folder_tree(path):
    """폴더 크기와 바로 아래 폴더들의 크기. 실제로 차지한 블록 기준입니다.

    권한 없는 하위 폴더(#recycle 등)가 있어도 du는 합계를 출력하고 1로 끝나므로 출력된 값을 씁니다.
    """
    result = subprocess.run(['du', '--block-size=1', '--max-depth=1', path], capture_output=True, text=True)
    broken = next((error for error in NETWORK_ERRORS if error in result.stderr), None)
    if broken:
        raise NasUnavailable(f'{path}: {broken}')
    total, children = None, []
    for line in result.stdout.splitlines():
        size, _, name = line.partition('\t')
        if not size.isdigit():
            continue
        if name.rstrip('/') == path.rstrip('/'):
            total = int(size)
        else:
            children.append({'name': os.path.basename(name), 'bytes': int(size)})
    return total, sorted(children, key=lambda row: -row['bytes'])


def mount_source(mount):
    """마운트 주소. x-systemd.automount면 autofs 줄 위에 실제 cifs 줄이 겹치므로 마지막 줄을 씁니다."""
    source = ''
    for line in Path('/proc/mounts').read_text(encoding='utf-8').splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == str(mount):
            source = parts[0]
    return source


def measure(mount, jobs):
    try:
        names = sorted(e.name for e in os.scandir(mount)
                       if e.is_dir(follow_symlinks=False) and not e.name.startswith('.'))
        with ThreadPoolExecutor(jobs) as pool:
            trees = list(pool.map(folder_tree, [str(mount/name) for name in names]))
        return names, trees, shutil.disk_usage(mount)
    except OSError as error:
        raise NasUnavailable(str(error)) from error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mount')
    parser.add_argument('--server', default='iGDSL-Aurora')
    parser.add_argument('--jobs', type=int, default=6)
    parser.add_argument('--tries', type=int, default=6, help='연결이 끊겼을 때 다시 재는 횟수')
    parser.add_argument('--wait', type=int, default=600, help='다시 재기 전 기다리는 초')
    parser.add_argument('--no-copy', action='store_true')
    args = parser.parse_args()
    mount = Path(args.mount)
    if not mount_source(mount):
        raise SystemExit(f'{mount} 이(가) 마운트되어 있지 않습니다.')
    log(f'{mount} 측정 시작')
    for attempt in range(1, args.tries + 1):
        try:
            names, trees, usage = measure(mount, args.jobs)
            break
        except NasUnavailable as error:
            log(f'NAS 연결 끊김 ({attempt}/{args.tries}): {error}')
            if attempt == args.tries:
                log('포기합니다. 이전 결과를 그대로 둡니다.')
                return 1
            time.sleep(args.wait)
    source = mount_source(mount)
    data = {'mount': str(mount), 'source': source, 'server': args.server, 'measured_at': time.time(),
            'total': usage.total, 'used': usage.used, 'free': usage.free,
            'folders': [{'name': n, 'bytes': total, 'children': children}
                        for n, (total, children) in zip(names, trees) if total is not None]}
    text = json.dumps(data, ensure_ascii=False)
    if args.no_copy:
        print(text)
        return 0
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/'nas_folders.json'
        path.write_text(text, encoding='utf-8')
        os.chmod(path, 0o644)
        subprocess.run(['docker', 'compose', 'cp', str(path), 'portal:/app/data/nas_folders.json'],
                       cwd=ROOT/'nas', check=True)
    log(f'완료: 폴더 {len(data["folders"])}개')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
