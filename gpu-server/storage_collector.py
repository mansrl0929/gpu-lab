#!/usr/bin/env python3
"""Measure each user's folder on the data disks and publish node_exporter metrics.

Reads sizes only. Creates nothing, deletes nothing, changes no permissions.
Paths come from /etc/gpu-lab/storage.conf (one mount point per line) or argv.
"""
import argparse
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

CONFIG = Path('/etc/gpu-lab/storage.conf')
SKIP = {'lost+found', '.Trash-1000', 'snap'}


def quote(value):
    return str(value).replace('\\', '\\\\').replace('\n', '\\n').replace('"', '\\"')


def mounts(arguments):
    if arguments:
        return [Path(p) for p in arguments]
    if CONFIG.exists():
        return [Path(line.strip()) for line in CONFIG.read_text(encoding='utf-8').splitlines()
                if line.strip() and not line.startswith('#')]
    return []


def folder_bytes(path):
    """du is far faster than walking the tree in Python on a multi-terabyte disk.

    du still prints the total when a file vanishes mid-scan or one subfolder is unreadable,
    but exits 1. A running job that writes and deletes files would then hide the whole folder,
    so the printed total is kept and only a missing total counts as a failure.
    """
    # -b(겉보기 크기)는 크기만 잡아 둔 sparse 파일을 전부 세어 디스크보다 커질 수 있어,
    # 실제로 차지한 블록을 바이트로 셉니다.
    result = subprocess.run(['du', '-s', '--block-size=1', '--one-file-system', str(path)],
                            capture_output=True, text=True, timeout=900)
    try:
        return int(result.stdout.strip().splitlines()[-1].split('\t', 1)[0])
    except (IndexError, ValueError):
        return None


NETWORK_FILESYSTEMS = {'cifs', 'smb3', 'smbfs', 'nfs', 'nfs4', 'fuse.sshfs'}


def mount_info(path):
    """Return (filesystem, source device) for the mount holding this path."""
    try:
        mounts = Path('/proc/mounts').read_text(encoding='utf-8').splitlines()
    except OSError:
        return '', ''
    best, kind, source = '', '', ''
    for line in mounts:
        parts = line.split()
        if len(parts) >= 3 and str(path).startswith(parts[1]) and len(parts[1]) >= len(best):
            best, source, kind = parts[1], parts[0], parts[2]
    return kind, source


def is_network(path):
    """du over a mounted share is far too slow, so those disks report capacity only."""
    return mount_info(path)[0] in NETWORK_FILESYSTEMS


def collect(paths):
    lines = ['# HELP lab_storage_total_bytes Capacity of a data disk.', '# TYPE lab_storage_total_bytes gauge',
             '# HELP lab_storage_used_bytes Space in use on a data disk.', '# TYPE lab_storage_used_bytes gauge',
             '# HELP lab_storage_free_bytes Space left on a data disk.', '# TYPE lab_storage_free_bytes gauge',
             '# HELP lab_storage_user_bytes Space used by one user folder.', '# TYPE lab_storage_user_bytes gauge']
    for mount in paths:
        if not mount.is_dir():
            continue
        usage = shutil.disk_usage(mount)
        filesystem, source = mount_info(mount)
        network = filesystem in NETWORK_FILESYSTEMS
        label = (f'mount="{quote(mount)}",kind="{"network" if network else "local"}",'
                 f'source="{quote(source)}"')
        lines += [f'lab_storage_total_bytes{{{label}}} {usage.total}',
                  f'lab_storage_used_bytes{{{label}}} {usage.used}',
                  f'lab_storage_free_bytes{{{label}}} {usage.free}']
        if network:
            continue
        # 폴더마다 이름 그대로 내보냅니다. 누구 폴더인지는 포털이 계정 목록과
        # folder_owners(예: boram → marob)로 정하고, 윈도우 잔여 폴더는 포털에서 빠집니다.
        device = os.stat(mount).st_dev
        for entry in sorted(os.scandir(mount), key=lambda e: e.name):
            if not entry.is_dir(follow_symlinks=False) or entry.name in SKIP:
                continue
            # / 를 잴 때 /proc, /sys, /boot 같은 다른 파일시스템은 이 디스크가 아니므로 뺍니다.
            if os.stat(entry.path, follow_symlinks=False).st_dev != device:
                continue
            size = folder_bytes(entry.path)
            if size is not None:
                lines.append(f'lab_storage_user_bytes{{{label},user="{quote(entry.name)}"}} {size}')
    return lines


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mounts', nargs='*')
    parser.add_argument('--output', default='/var/lib/prometheus/node-exporter/gpu_lab_storage.prom')
    arguments = parser.parse_args()
    target = Path(arguments.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    paths = mounts(arguments.mounts)
    try:
        lines = collect(paths)
        success = 1 if paths else 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f'Storage collector failed: {type(exc).__name__}', flush=True)
        lines, success = [], 0
    lines += ['# TYPE lab_storage_collector_success gauge', f'lab_storage_collector_success {success}',
              '# TYPE lab_storage_collector_timestamp_seconds gauge',
              f'lab_storage_collector_timestamp_seconds {time.time()}']
    fd, name = tempfile.mkstemp(dir=target.parent, prefix='.storage-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write('\n'.join(lines)+'\n')
        os.chmod(name, 0o644)
        os.replace(name, target)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return 0 if success else 1


if __name__ == '__main__':
    raise SystemExit(main())
