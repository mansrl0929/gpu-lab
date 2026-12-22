#!/usr/bin/env python3
"""NAS 맨 위 폴더별 크기를 재서 포털 저장공간 화면에 넘깁니다.

    python3 scripts/nas_folders.py /mnt/nas-jdh            # Aurora, munkiyeong cron으로 매일 밤
    python3 scripts/nas_folders.py /mnt/nas-jdh --no-copy  # 결과 JSON만 출력

읽기만 합니다. 네트워크 공유라 전체를 훑는 데 30분 넘게 걸리므로 수집기(30분 주기)와 따로 돕니다.
결과는 포털 컨테이너의 /app/data/nas_folders.json(데이터 볼륨)에 들어갑니다.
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


def folder_tree(path):
    """폴더 크기와 바로 아래 폴더들의 크기. 실제로 차지한 블록 기준입니다.

    권한 없는 하위 폴더(#recycle 등)가 있어도 du는 합계를 출력하고 1로 끝나므로 출력된 값을 씁니다.
    """
    result = subprocess.run(['du', '--block-size=1', '--max-depth=1', path], capture_output=True, text=True)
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
    for line in Path('/proc/mounts').read_text(encoding='utf-8').splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == str(mount):
            return parts[0]
    return ''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mount')
    parser.add_argument('--server', default='iGDSL-Aurora')
    parser.add_argument('--jobs', type=int, default=6)
    parser.add_argument('--no-copy', action='store_true')
    args = parser.parse_args()
    mount = Path(args.mount)
    source = mount_source(mount)
    if not source:
        raise SystemExit(f'{mount} 이(가) 마운트되어 있지 않습니다.')
    names = sorted(e.name for e in os.scandir(mount) if e.is_dir(follow_symlinks=False) and not e.name.startswith('.'))
    with ThreadPoolExecutor(args.jobs) as pool:
        trees = list(pool.map(folder_tree, [str(mount/name) for name in names]))
    usage = shutil.disk_usage(mount)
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
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
