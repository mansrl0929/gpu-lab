"""Advisory notices only. Nothing here stops a process or changes GPU permissions."""
from datetime import datetime, timedelta

LEVELS = {'danger': 0, 'warning': 1, 'info': 2}
STARTING_SOON = timedelta(minutes=30)
OVERRUN_WINDOW = timedelta(hours=2)


def _parse(value, tzinfo=None):
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=tzinfo)


def _users(metric):
    return {p['user'] for p in metric.get('processes') or []}


def build_alerts(gpus, reservations, timestamp, errors=(), users=()):
    """Return the notices shown in the portal, most urgent first.

    Covers the operating guide's reference notices: a reserved GPU used by
    someone else, a reservation that ended while the work keeps running,
    offline servers, and states the collectors cannot confirm.
    """
    names = {u['linux_username']: u.get('display_name') for u in users if u.get('linux_username')}
    show = lambda user: names.get(user) or user
    alerts = [{'level': 'danger', 'resource': None, 'title': '연동 오류', 'message': message} for message in errors]
    for gpu in gpus:
        state, metric, reservation = gpu['state'], gpu.get('metrics') or {}, gpu.get('reservation')
        if state == 'CONFLICT':
            alerts.append({'level': 'danger', 'resource': gpu['id'], 'title': '사용 조정 필요',
                           'message': '예약·실사용 겹침 · 사용자끼리 확인 필요 · 작업 강제 중단 없음'})
        elif state == 'BORROWED':
            started = reservation and timestamp - _parse(reservation['start'], timestamp.tzinfo) <= STARTING_SOON
            owner = (reservation or {}).get('owner_name') or (reservation or {}).get('owner_linux') or '예약자'
            alerts.append({'level': 'warning', 'resource': gpu['id'],
                           'title': '예약 시간에 다른 사용자 사용 중' if started else '대여 사용 중',
                           'message': f'예약자 {owner} · 사용 중 {", ".join(sorted(show(u) for u in _users(metric))) or "다른 사용자"} · 반납 시점 협의'})
        elif state == 'OFFLINE':
            alerts.append({'level': 'warning', 'resource': gpu['id'], 'title': '오프라인',
                           'message': '최근 GPU 수치 없음 · 서버 전원·네트워크·수집기 확인 (드라이버 업데이트 후 미재부팅도 원인)'})
        elif state == 'UNKNOWN':
            alerts.append({'level': 'info', 'resource': gpu['id'], 'title': '확인 필요',
                           'message': '예약·실사용 정보 부족 · 쓰기 전 직접 확인'})
        if state == 'UNRESERVED_IN_USE' and not reservation:
            running = _users(metric)
            ended = [r for r in reservations if gpu['id'] in r['resources'] and running and r.get('owner_linux') in running
                     and timedelta(0) <= timestamp - _parse(r['end'], timestamp.tzinfo) <= OVERRUN_WINDOW]
            if ended:
                last = max(ended, key=lambda r: r['end'])
                alerts.append({'level': 'warning', 'resource': gpu['id'], 'title': '예약 종료 후 사용 지속',
                               'message': f'{last.get("owner_name") or last["owner_linux"]} 예약 '
                                          f'{_parse(last["end"], timestamp.tzinfo).strftime("%H:%M")} 종료 · 작업 계속 실행 중 · 계속 쓰면 예약 연장'})
    return sorted(alerts, key=lambda a: LEVELS[a['level']])
