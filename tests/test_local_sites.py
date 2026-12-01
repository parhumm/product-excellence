"""Explicit local test origins stay on this Mac and never open another private service."""
import asyncio
import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import AsyncMock

import pytest
from engine import policy
from engine.contracts import Mission, NetworkProfile


@pytest.fixture
def approval(tmp_path, monkeypatch):
    path = tmp_path / 'local-sites.json'
    monkeypatch.setattr(policy, 'LOCAL_SITES', path)
    monkeypatch.setattr(policy, 'CONSOLE_PORTS', {8741, 8742})
    return path


def test_local_approval_is_exact_and_machine_owned(approval):
    m = {'url': 'http://shop-test.local/', 'allowed_domains': ['shop-test.local']}
    url = m['url'] + 'wp-admin/'
    assert not policy.network_allowed(url, m, ['127.0.0.1'])
    # An imported mission cannot provide its own permission.
    assert not policy.network_allowed(url, {**m, 'local_sites': [m['url']]}, ['127.0.0.1'])
    approval.write_text(json.dumps([m['url']]))
    assert policy.allowed_url(url, m)
    assert policy.network_allowed(url, m, ['127.0.0.1', '::1'])
    assert policy.network_allowed('http://shop-test.local:80/a', m, ['127.0.0.1'])
    for other in ['https://shop-test.local/a', 'http://shop-test.local:8080/a',
                  'http://www.shop-test.local/a', 'http://127.0.0.1/a',
                  'http://other.local/a', 'http://user:secret@shop-test.local/a']:
        assert not policy.network_allowed(other, m, ['127.0.0.1'])
    # Approving a second site does not make it a subresource of the first.
    approval.write_text(json.dumps([m['url'], 'http://other.local']))
    assert not policy.network_allowed('http://other.local/', m, ['127.0.0.1'])
    for addresses in [[], ['192.168.1.1'], ['10.0.0.1'], ['169.254.169.254'],
                      ['127.0.0.1', '192.168.1.1'], ['127.0.0.1', '8.8.8.8'], ['invalid']]:
        assert not policy.network_allowed(url, m, addresses)
    assert policy.network_allowed('https://public.example/a', m, ['8.8.8.8'])
    approval.unlink()
    assert not policy.network_allowed(url, m, ['127.0.0.1'])


def test_a_second_approved_loopback_origin_serves_an_approved_local_mission(approval):
    m = {'url': 'http://localhost:3000/', 'allowed_domains': []}
    api = 'http://localhost:8085/covers/a%20b.jpg'
    approval.write_text(json.dumps(['http://localhost:3000']))
    assert not policy.network_allowed(api, m, ['127.0.0.1'])
    assert policy.refusal(api, m, ['127.0.0.1']) == (
        f'http://localhost:8085 is a local site that is not approved on this machine. '
        f'Add "http://localhost:8085" to {approval} and start the run again')
    approval.write_text(json.dumps(['http://localhost:3000', 'http://localhost:8085', 'http://127.0.0.1:9000',
                                    'http://[::1]:9001', 'http://other.local', 'http://localhost:8742']))
    assert policy.network_allowed(api, m, ['127.0.0.1', '::1'])
    assert policy.network_allowed('http://127.0.0.1:9000/x', m, ['127.0.0.1'])
    assert policy.network_allowed('http://[::1]:9001/x', m, ['::1'])
    # Navigation and the journey's own writes reach the same origins the network does, under any loopback name.
    for other in ['http://127.0.0.1:9000/api', 'http://[::1]:9001/api']:
        assert policy.allowed_url(other, m)
        assert policy.mutation_allowed('POST', other, {**m, 'mode': 'journey'})
        assert not policy.mutation_allowed('POST', other, {**m, 'mode': 'audit'})
    assert not policy.allowed_url('http://127.0.0.1:9002/api', m)
    assert not policy.allowed_url('http://other.local/', m)
    # Stored credentials write only to the mission's own domains, and the password is typed only on its own origin.
    signed = {**m, 'mode': 'audit', 'login_identifier': 'tester@example.test'}
    assert policy.mutation_allowed('POST', 'http://localhost:3000/login', signed)
    assert not policy.mutation_allowed('POST', 'http://127.0.0.1:9000/api', signed)
    assert policy.credential_origin('http://localhost:3000/login', signed)
    for other in ['http://127.0.0.1:9000/login', 'http://localhost:8085/login']:
        assert not policy.credential_origin(other, signed)
    rival = {'url': 'https://shop.example/', 'allowed_domains': [], 'competitors': ['https://rival.example/'],
             'login_identifier': 'tester@example.test'}
    assert policy.credential_origin('https://www.shop.example/login', rival)
    assert not policy.credential_origin('https://rival.example/login', rival)
    assert not policy.mutation_allowed('POST', 'https://rival.example/login', rival)
    # On a local site another scheme is another service, even where it passes the navigation checks.
    approval.write_text(json.dumps(['http://localhost']))
    demo = {'url': 'http://localhost/demo', 'allowed_domains': [], 'login_identifier': 'tester@example.test'}
    assert policy.allowed_url('https://localhost/demo', demo)
    assert policy.credential_origin('http://localhost/demo/login', demo)
    assert not policy.credential_origin('https://localhost/demo', demo)
    built_in = {'url': 'http://127.0.0.1:8085/demo', 'allowed_domains': [], 'login_identifier': 'tester@example.test'}
    assert not policy.credential_origin('https://127.0.0.1:8085/demo', built_in)
    # The same holds for a mission on an approved hostname.
    named = {'url': 'http://shop-test.local/', 'allowed_domains': []}
    approval.write_text(json.dumps(['http://shop-test.local', 'http://localhost:8085', 'http://other.local',
                                    'http://localhost:8742']))
    assert policy.network_allowed(api, named, ['127.0.0.1'])
    # A second hostname is never held to a checked address, and a console port is never reached.
    assert not policy.network_allowed('http://other.local/', named, ['127.0.0.1'])
    assert 'only localhost or a loopback address' in policy.refusal('http://other.local/', named, ['127.0.0.1'])
    assert not policy.network_allowed('http://localhost:8742/api/state', named, ['127.0.0.1'])
    assert "console's own port" in policy.refusal('http://localhost:8742/api/state', named, ['127.0.0.1'])
    assert 'private network' in policy.refusal('http://localhost:8085/', named, ['127.0.0.1', '10.0.0.1'])
    # Writes still follow the mode: an audit stays read-only, a journey reaches its own API.
    approval.write_text(json.dumps(['http://localhost:3000', 'http://localhost:8085']))
    assert not policy.mutation_allowed('POST', api, {**m, 'mode': 'audit'})
    assert policy.mutation_allowed('POST', api, {**m, 'mode': 'journey'})
    # A mission that does not start on an approved local site reaches none of them.
    public = {'url': 'https://shop.example/', 'allowed_domains': []}
    assert not policy.network_allowed(api, public, ['127.0.0.1'])
    assert 'reached only by a mission that starts on an approved local site' in policy.refusal(api, public, ['127.0.0.1'])


@pytest.mark.parametrize('contents', ['{}', 'null', 'broken', '[12]',
    '["http://shop-test.local/path"]', '["http://shop-test.local?x=1"]',
    '["http://shop-test.local#x"]', '["http://*.local"]'])
def test_invalid_approval_never_grants_access(approval, contents):
    approval.write_text(contents)
    m = {'url': 'http://shop-test.local/', 'allowed_domains': []}
    assert not policy.network_allowed(m['url'], m, ['127.0.0.1'])


def test_console_ports_stay_protected_even_when_listed(approval):
    sites = [f'http://{host}:{port}' for host in ['localhost', '127.0.0.1', 'console.local']
             for port in [8741, 8742]]
    approval.write_text(json.dumps(sites))
    for site in sites:
        m = {'url': site, 'allowed_domains': []}
        assert not policy.network_allowed(site + '/api/state', m, ['127.0.0.1'])
    demo = {'url': 'http://localhost:8741/demo', 'allowed_domains': []}
    assert policy.network_allowed(demo['url'], demo, ['127.0.0.1'])
    assert not policy.network_allowed('http://localhost:8741/api/state', demo, ['127.0.0.1'])


def test_local_approval_keeps_action_and_write_policy(approval):
    site = 'http://127.0.0.1:8033'
    approval.write_text(json.dumps([site]))
    m = {'url': site, 'allowed_domains': [], 'mode': 'audit'}
    assert policy.allowed_url(site + '/login', m)
    assert not policy.mutation_allowed('POST', site + '/login', m)
    assert policy.mutation_allowed('POST', site + '/login', {**m, 'mode': 'journey'})
    assert not policy.action_allowed({'type': 'click'}, m, {'text': 'Delete account'})[0]
    assert not policy.mutation_allowed('POST', 'http://127.0.0.1:8034/login', {**m, 'mode': 'journey'})


def test_actual_console_port_is_protected(approval):
    import app as console
    from starlette.requests import Request
    from starlette.responses import Response
    port = 8877
    approval.write_text(json.dumps([f'http://console.local:{port}']))
    request = Request({'type': 'http', 'method': 'GET', 'scheme': 'http', 'path': '/',
                       'query_string': b'', 'headers': [(b'host', f'localhost:{port}'.encode())],
                       'server': ('127.0.0.1', port)})
    asyncio.run(console.local_boundary(request, AsyncMock(return_value=Response())))
    m = {'url': f'http://console.local:{port}', 'allowed_domains': []}
    assert not policy.network_allowed(m['url'] + '/api/state', m, ['127.0.0.1'])


def test_real_runner_local_site_and_cross_port_subresource(tmp_path, monkeypatch, approval):
    from engine import runner as runtime
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.server.server_port, self.path))
            body = (f'<!doctype html><html lang="en"><title>Local test site</title>'
                    f'<main><h1>Actual local page</h1><label for="pw">Password</label><input id="pw" type="password"></main><script>'
                    f'fetch("/ping");fetch("http://127.0.0.1:{other.server_port}/private").catch(()=>{{}});'
                    f'</script></html>') if self.path == '/' else 'ok'
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    other = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    site = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    for server in [other, site]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{site.server_port}/'
    saved = []

    async def write(kind, value):
        saved.append(copy.deepcopy(value))
        return value

    def run(id):
        mission = Mission(name='Local browser regression', url=url, goal='Inspect the actual local page',
                          mode='audit', provider='none', max_seconds=60, pillars=['functionality']).model_dump()
        record = dict(id=id, mission_id=id, mission=mission, status='queued',
                      network_snapshot=NetworkProfile(name='Baseline').model_dump(), observations=[], actions=[],
                      events=[], findings=[], http=[], console=[], coverage={}, ai_calls=0, ai_usage=[],
                      ai_totals={}, replay_of='', baseline_id='')
        monkeypatch.setattr(runtime, 'read', AsyncMock(return_value=record))
        asyncio.run(runtime.Runner().execute(id))
        return saved[-1]

    monkeypatch.setattr(runtime, 'DATA', tmp_path)
    (tmp_path / 'artifacts').mkdir()
    monkeypatch.setattr(runtime, 'ARTIFACTS', tmp_path / 'artifacts')
    monkeypatch.setattr(runtime, 'write', write)
    monkeypatch.setattr(runtime.hub, 'enabled', lambda: False)
    try:
        denied = run('unapproved')
        assert denied['status'] == 'blocked'
        assert 'local-sites.json' in denied['error']
        assert denied['blocked_request_log'][0]['reason'].startswith(f'http://127.0.0.1:{site.server_port} is a local site that is not approved')
        assert not requests
        approval.write_text(json.dumps([url]))
        permitted = run('approved')
        assert permitted['status'] == 'completed', permitted.get('error')
        assert any(o['title'] == 'Local test site' for o in permitted['observations'])
        observation = permitted['observations'][0]
        masks = observation['screenshot_masks']
        assert len(masks) == 1 and masks[0]['box']['width'] > 0
        password = next(c for c in observation['controls'] if c.get('input_type') == 'password')
        assert masks[0]['id'] == password['id']
        assert set(masks[0]) == {'id', 'box'}  # Mask metadata never includes field values.
        assert (site.server_port, '/ping') in requests
        assert not any(port == other.server_port for port, _ in requests)
        assert any('/private' in b['url'] for b in permitted['blocked_request_log'])
        assert permitted['gate'] == 'warn'  # A blocked resource is incomplete coverage, never a clean pass.
        # The summary names the blocked origin and the line that would approve it.
        other_origin = f'http://127.0.0.1:{other.server_port}'
        assert any(f'Add "{other_origin}" to {approval}' in fact for fact in permitted['executive_summary']['facts'])
        # Approving that second loopback origin as well lets the page's own resource load.
        approval.write_text(json.dumps([url, other_origin]))
        both = run('both')
        assert both['status'] == 'completed', both.get('error')
        assert (other.server_port, '/private') in requests and not both.get('blocked_request_log')
    finally:
        for server in [site, other]:
            server.shutdown()
            server.server_close()


def test_an_unapproved_local_target_is_refused_before_a_browser_starts(approval):
    from engine.runner import unapproved_local
    site = {'url': 'http://127.0.0.1:8080/', 'allowed_domains': []}
    refused = asyncio.run(unapproved_local(site))
    assert 'http://127.0.0.1:8080 is a local site that is not approved' in refused and str(approval) in refused
    approval.write_text(json.dumps(['http://127.0.0.1:8080']))
    assert asyncio.run(unapproved_local(site)) == ''
    assert 'own port' in asyncio.run(unapproved_local({'url': 'http://127.0.0.1:8742/', 'allowed_domains': []}))
    assert 'private network' in asyncio.run(unapproved_local({'url': 'http://10.0.0.1/', 'allowed_domains': []}))
    # The shipped demo and a name that does not resolve are left to the runtime guard.
    assert asyncio.run(unapproved_local({'url': 'http://127.0.0.1:8741/demo/', 'allowed_domains': []})) == ''
    assert asyncio.run(unapproved_local({'url': 'http://pex-nowhere.invalid/', 'allowed_domains': []})) == ''


def test_an_approved_hostname_is_held_to_the_address_it_was_checked_at(tmp_path, monkeypatch, approval):
    from engine import runner as runtime
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(b'<!doctype html><html lang="en"><title>Pinned site</title><main><h1>Pinned</h1></main></html>')

        def log_message(self, *args):
            pass

    site = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    # .test never resolves in public DNS, so Chromium can reach this name only through the pin.
    url = f'http://pex-pinned.test:{site.server_port}/'
    approval.write_text(json.dumps([url.rstrip('/')]))
    answers = []
    from playwright.async_api import BrowserType
    launch = BrowserType.launch

    async def behind_a_proxy(self, **options):
        # A proxy setting made before the runner's own, as a system proxy is; a proxy would resolve the name itself.
        options['args'] = [f'--proxy-server=http://127.0.0.1:{site.server_port}', *options.get('args', [])]
        return await launch(self, **options)

    monkeypatch.setattr(BrowserType, 'launch', behind_a_proxy)

    async def rebinding(host, port):
        # The first answer is the one checked; any later one points at another private network.
        answers.append(host)
        return ['127.0.0.1'] if len(answers) == 1 else ['192.168.1.10']

    saved = []

    async def write(kind, value):
        saved.append(copy.deepcopy(value))
        return value

    def run(id, network=None, **fields):
        mission = Mission(name='Pinned local site', url=url, goal='Inspect the pinned page', mode='audit',
                          provider='none', max_seconds=60, pillars=['functionality'], **fields).model_dump()
        record = dict(id=id, mission_id=id, mission=mission, status='queued',
                      network_snapshot=network or NetworkProfile(name='Baseline').model_dump(), observations=[], actions=[],
                      events=[], findings=[], http=[], console=[], coverage={}, ai_calls=0, ai_usage=[],
                      ai_totals={}, replay_of='', baseline_id='')
        monkeypatch.setattr(runtime, 'read', AsyncMock(return_value=record))
        asyncio.run(runtime.Runner().execute(id))
        return saved[-1]

    monkeypatch.setattr(runtime, 'DATA', tmp_path)
    (tmp_path / 'artifacts').mkdir()
    monkeypatch.setattr(runtime, 'ARTIFACTS', tmp_path / 'artifacts')
    monkeypatch.setattr(runtime, 'write', write)
    monkeypatch.setattr(runtime, 'addresses', rebinding)
    monkeypatch.setattr(runtime.hub, 'enabled', lambda: False)
    try:
        pinned = run('pinned')
        assert pinned['status'] == 'completed', pinned.get('error')
        # Asked for the path directly; through the proxy it would be asked for the absolute URL.
        assert any(o['title'] == 'Pinned site' for o in pinned['observations']) and requests and set(requests) <= {'/', '/favicon.ico'}
        # Resolved once, at the start; the rebinding answer was never asked for, let alone used.
        assert answers == ['pex-pinned.test'] and not pinned.get('blocked_request_log')
        # A browser elsewhere, or one behind a proxy, would open its own loopback instead of this Mac's.
        remote = run('remote', network=NetworkProfile(name='Linux', backend='netem').model_dump())
        assert remote['status'] == 'blocked' and 'connects directly' in remote['error']
        firefox = run('firefox', browser='firefox')
        assert firefox['status'] == 'blocked' and 'only in Chromium' in firefox['error']
        # Approval is for this machine: a public answer at the start is refused, not pinned.
        monkeypatch.setattr(runtime, 'addresses', AsyncMock(return_value=['8.8.8.8']))
        public = run('public')
        assert public['status'] == 'blocked' and 'only to this machine' in public['error']
    finally:
        site.shutdown()
        site.server_close()
