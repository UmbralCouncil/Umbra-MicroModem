"""Discover routable workloads; authorization remains independent of discovery."""
import json
from pathlib import Path
import re

POLICY = Path('/etc/micromodem/route-services.json')
DROPINS = Path('/run/systemd/system')
NAME = re.compile(r'[A-Za-z0-9_@.-]+\.service\Z')
WAYDROID = 'waydroid-container.service'
WAYDROID_INTERFACE = Path('/sys/class/net/waydroid0')
ROOT_STATE = Path('/var/lib/micromodem/gateway')


def approved():
    value = json.loads(POLICY.read_text()) if POLICY.exists() else []
    if not isinstance(value, list) or any(not isinstance(v, str) or not NAME.fullmatch(v) for v in value):
        raise ValueError('Invalid administrator service-routing policy')
    return set(value)


def routed():
    # Keep obsolete routes visible even if an administrator removes approval.
    return sorted(path.parent.name[:-2] for path in DROPINS.glob('*.service.d/90-micromodem-route.conf')
                  if NAME.fullmatch(path.parent.name[:-2]))


def discover(run):
    units = json.loads(run(['systemctl', 'list-units', '--type=service', '--state=running', '--output=json', '--no-pager']))
    if not isinstance(units, list):
        raise ValueError('Invalid system service discovery response')
    allowed, managed = approved(), set(routed())
    result = []
    waydroid_running = False
    for row in units:
        name = row.get('unit', '')
        if not NAME.fullmatch(name):
            continue
        if name == WAYDROID:
            waydroid_running = True
            continue
        denied = name.startswith(('micromodem.', 'docker.')) or any(v in name.lower() for v in ('vpn', 'proton'))
        if name not in managed and (name not in allowed or denied):
            continue
        result.append(dict(id=name, label=row.get('description') or name, supported=True,
                           running=True, routed=name in managed,
                           reason='Remove obsolete managed route' if name not in allowed or denied else 'Restart into gateway namespace'))
    known = {row['id'] for row in result}
    for name in sorted(managed - known):
        result.append(dict(id=name, label=name + ' (stopped)', supported=True, routed=True, running=False,
                           reason='Remove this saved route before stopping the gateway'))
    waydroid_route = (ROOT_STATE / 'route-waydroid').exists()
    if (waydroid_running and WAYDROID_INTERFACE.exists()) or waydroid_route:
        result.append(dict(id=WAYDROID, label='Waydroid', supported=True,
                           routed=waydroid_route, running=waydroid_running and WAYDROID_INTERFACE.exists(),
                           reason='Route Waydroid traffic without restarting it' if waydroid_running and WAYDROID_INTERFACE.exists()
                           else 'Remove saved Waydroid route; its network interface is unavailable'))
    return result


def apply(req, run, gateway, state):
    target, enable = req.get('target'), req.get('enable')
    if not isinstance(target, str) or not isinstance(enable, bool):
        raise ValueError('Invalid workload request')
    if not NAME.fullmatch(target):
        raise ValueError('Invalid service name')
    if target == WAYDROID:
        route = state / 'route-waydroid'
        if enable:
            if route.exists():
                return 'Waydroid already has gateway routing enabled.'
            if not WAYDROID_INTERFACE.exists():
                raise ValueError('Waydroid must be running with waydroid0 available')
            units = json.loads(run(['systemctl', 'list-units', '--type=service', '--state=running', '--output=json', '--no-pager']))
            if not isinstance(units, list) or not any(row.get('unit') == WAYDROID for row in units):
                raise ValueError('Waydroid container service must be running')
            gateway('route-waydroid')
        else:
            if not route.exists():
                raise ValueError('Waydroid has no managed route to remove')
            gateway('unroute-waydroid')
        return f'Waydroid gateway routing {"enabled" if enable else "disabled"}.'
    managed = set(routed())
    denied = target.startswith(('micromodem.', 'docker.')) or any(v in target.lower() for v in ('vpn', 'proton'))
    if enable and (target not in approved() or denied):
        raise ValueError('Service is not approved for namespace routing')
    if not enable and target not in managed:
        raise ValueError('Service has no managed route to remove')
    if enable and target in managed:
        return f'{target} already has gateway routing enabled.'
    current = {row['id']: row for row in discover(run)}
    running = current.get(target, {}).get('running', False)
    if enable and not running:
        raise ValueError('Service must be running to enable routing')
    dropin = DROPINS / (target + '.d') / '90-micromodem-route.conf'
    previous = dropin.read_text() if dropin.exists() else None
    from configuration import atomic_write
    if enable:
        gateway('service-network')
        dropin.parent.mkdir(mode=0o755, exist_ok=True)
        atomic_write(dropin, '[Service]\nNetworkNamespacePath=/run/netns/mm-services\n'
                     'BindReadOnlyPaths=/run/micromodem/service-resolv.conf:/etc/resolv.conf\n')
    else:
        dropin.unlink(missing_ok=True)
    try:
        run(['systemctl', 'daemon-reload'])
        if running:
            run(['systemctl', 'restart', target])
    except Exception:
        if previous is None:
            dropin.unlink(missing_ok=True)
        else:
            atomic_write(dropin, previous)
        try:
            run(['systemctl', 'daemon-reload'])
            if running:
                run(['systemctl', 'restart', target])
        except Exception:
            pass
        raise
    suffix = ' and restarted' if running else ''
    return f'{target}: gateway routing {"enabled" if enable else "disabled"}{suffix}.'
