"""OCR processes routed by the deployed Nginx `upstream ocr` block.

The Nginx upstream is the source of truth: it must list exactly the OCR
processes that run, because a refused last attempt becomes a 502.
"""
import re
from pathlib import Path

NGINX_CONF = Path('/data/hsbc/config/nginx/gpu3090.conf')
SUPERVISOR_CONF = Path('/data/hsbc/config/supervisor/gpu3090.conf')


def _uncommented(text):
    return '\n'.join(line.split('#', 1)[0] for line in text.splitlines())


def ocr_backend_ports(conf=NGINX_CONF):
    """Loopback ports of the `upstream ocr` servers, in listed order."""
    block = re.search(r'upstream\s+ocr\s*\{([^}]*)\}', _uncommented(Path(conf).read_text()))
    if not block:
        raise RuntimeError('ocr_upstream_missing')
    servers = re.findall(r'^\s*server\s+([^;]+);', block.group(1), re.M)
    ports = []
    for server in servers:
        match = re.fullmatch(r'127\.0\.0\.1:(\d+)\s+max_fails=0', server.strip())
        if not match:
            raise RuntimeError('ocr_upstream_server_invalid')
        ports.append(int(match.group(1)))
    if not ports or len(set(ports)) != len(ports):
        raise RuntimeError('ocr_upstream_invalid')
    return ports


def ocr_programs(conf=SUPERVISOR_CONF):
    """Supervisor OCR programs as {name: {'port': int, 'autostart': bool, 'command': str, 'environment': str}}."""
    programs = {}
    for name, body in re.findall(r'^\[program:(hsbc-ocr(?:-\d+)?)\]\n((?:(?!\[).*\n?)*)', _uncommented(Path(conf).read_text()), re.M):
        values = dict(line.split('=', 1) for line in body.splitlines() if '=' in line)
        port = re.search(r'--port (\d+) ', values['command'])
        if not port:
            raise RuntimeError('ocr_program_port_missing')
        programs[name] = {'port': int(port.group(1)), 'autostart': values.get('autostart') == 'true',
                          'command': values['command'], 'environment': values['environment']}
    return programs
