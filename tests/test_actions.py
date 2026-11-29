"""A worker's actions carried out by the real runner in a real browser, on a page built like many sites
build a date picker: day cells whose clicks a parent handles, two months that both have a 30th, a nested
area that scrolls by itself, a link refreshed from the keyboard and a menu whose labels are not its values."""
import asyncio
import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import AsyncMock

import pytest
from engine import policy
from engine.contracts import Mission, NetworkProfile

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Date range</title>
<style>td.day{cursor:pointer} td.off{cursor:not-allowed;color:#999} td{padding:4px}</style>
<body style="margin:0"><p id="status">Nothing picked</p>
<div id="dates" aria-label="Choose dates" style="height:180px;overflow:auto;border:1px solid">
 <table><caption>October</caption><tr><td class="day">29</td><td class="day">30</td><td class="day">31</td><td class="off">1</td></tr></table>
 <div style="height:150px"></div>
 <table><caption>November</caption><tr><td class="day">29</td><td class="day">30</td></tr></table>
</div>
<a href="#refreshed" id="refresh">Refresh</a>
<select id="every"><option value="daily">Daily</option><option value="weekly">Every week</option>
<option value="monthly">Every month</option><option value="twice" disabled>Twice a day</option>
<option value="d2">Daily</option></select>
<div style="height:2000px"></div>
<script>
const say=t=>document.getElementById('status').textContent=t;
document.getElementById('dates').addEventListener('click',e=>{const d=e.target.closest('td.day');
 if(d)say('Picked '+d.closest('table').querySelector('caption').textContent+' '+d.textContent)});
document.getElementById('dates').addEventListener('scroll',e=>say('Dates scrolled'));
addEventListener('scroll',()=>say('Page scrolled'));
addEventListener('hashchange',()=>say('Refreshed at '+location.hash));
document.getElementById('every').addEventListener('change',e=>say('Every: '+e.target.value));
</script></body></html>"""


@pytest.fixture
def site(tmp_path, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write(PAGE.encode() if self.path == '/' else b'')

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{server.server_port}/'
    approval = tmp_path / 'local-sites.json'
    approval.write_text(json.dumps([url]))
    monkeypatch.setattr(policy, 'LOCAL_SITES', approval)
    yield url
    server.shutdown()
    server.server_close()


def run_worker(tmp_path, monkeypatch, url, steps):
    """Run one exploration whose worker plays `steps`: each reads the action packet and returns an action."""
    from engine import runner as runtime
    saved, prompts = [], []

    async def write(kind, value):
        saved.append(copy.deepcopy(value))
        return value

    async def ai_call(provider, prompt, schema, *args, **kwargs):
        usage = runtime.ai.usage_record(provider, '', '', 'low')
        if 'Choose ONE legitimate next browser action' not in prompt:
            if 'findings' in json.dumps(schema):
                return {'findings': [], 'executive_summary': {'headline': 'Reviewed', 'summary': 'Done.', 'next_steps': []}}, usage
            return {'type': 'finish', 'target': '', 'value': '', 'options': [], 'reason': 'Judged', 'outcome': 'success'}, usage
        prompts.append(prompt)
        packet = json.loads(prompt.rsplit('\n', 1)[1])
        index = len(prompts) - 1
        action = steps[index](packet) if index < len(steps) else {'type': 'finish', 'outcome': 'success'}
        return {'target': '', 'value': '', 'options': [], 'reason': 'Scripted', 'outcome': 'continue', **action}, usage

    mission = Mission(name='Date picker', url=url, goal='Pick a date', mode='explore', provider='codex',
                      max_steps=len(steps) + 1, ai_budget=len(steps) + 4, max_seconds=120,
                      pillars=['functionality']).model_dump()
    record = dict(id='run', mission_id='run', mission=mission, status='queued',
                  network_snapshot=NetworkProfile(name='Baseline').model_dump(), observations=[], actions=[],
                  events=[], findings=[], http=[], console=[], coverage={}, ai_calls=0, ai_usage=[],
                  ai_totals={}, replay_of='', baseline_id='')
    monkeypatch.setattr(runtime, 'read', AsyncMock(return_value=record))
    monkeypatch.setattr(runtime, 'DATA', tmp_path)
    (tmp_path / 'artifacts').mkdir(exist_ok=True)
    monkeypatch.setattr(runtime, 'ARTIFACTS', tmp_path / 'artifacts')
    monkeypatch.setattr(runtime, 'write', write)
    monkeypatch.setattr(runtime.hub, 'enabled', lambda: False)
    monkeypatch.setattr(runtime.ai, 'call', ai_call)
    asyncio.run(runtime.Runner().execute('run'))
    return saved[-1], prompts


def control(packet, text):
    return next(c['id'] for c in packet['state']['controls'] if c.get('text') == text)


def menu(packet):
    return next(c['id'] for c in packet['state']['controls'] if c.get('tag') == 'select')


def test_cells_regions_keys_and_options_in_a_real_run(tmp_path, monkeypatch, site):
    seen = {}

    def scroll_dates(packet):
        controls = packet['state']['controls']
        seen['first'] = controls
        region = next(c for c in controls if c.get('text') == 'Choose dates')
        assert region.get('scrollable') is True
        return {'type': 'scroll', 'target': region['id'], 'value': 'down'}

    def pick_second_30(packet):
        seen['scrolled'] = packet['state']['controls']
        # Both months have a 30th; November's is the lower one now on screen.
        days = sorted((c for c in packet['state']['controls'] if c.get('text') == '30'), key=lambda c: c['box']['y'])
        return {'type': 'click', 'target': days[-1]['id']}

    steps = [scroll_dates, pick_second_30,
             lambda p: {'type': 'press', 'target': control(p, 'Refresh'), 'value': 'ENTER'},
             lambda p: {'type': 'select', 'target': menu(p), 'value': 'weekly'},
             lambda p: {'type': 'select', 'target': menu(p), 'value': 'Every month'},
             lambda p: {'type': 'select', 'target': menu(p), 'value': 'Daily'},
             lambda p: {'type': 'select', 'target': menu(p), 'value': 'Twice a day'},
             lambda p: {'type': 'select', 'target': menu(p), 'value': 'yearly'}]
    final, prompts = run_worker(tmp_path, monkeypatch, site, steps)
    actions = final['actions']
    assert [a['status'] for a in actions] == ['executed'] * 5 + ['failed'] * 3 + ['executed'], [(a['summary'], a.get('error')) for a in actions]

    # A pointer-styled cell is a control; a day that cannot be picked is not, and the scrolled-away month is not yet.
    first = [c['text'] for c in seen['first']]
    assert 'Choose dates' in first and first.count('30') == 1 and '1' not in first, first
    # The wheel went over the region, so the region moved and the page did not.
    scroll = actions[0]
    assert scroll['summary'].startswith('Scroll down in') and scroll['scrolled']['from'] == 0 and scroll['scrolled']['to'] > 0
    assert 'Dates scrolled' in final['observations'][1]['text'] and 'Page scrolled' not in final['observations'][1]['text']
    # Each 30th has its own ID and box, and the click reached the parent's handler for the cell the worker meant.
    thirties = [c for c in seen['scrolled'] if c['text'] == '30']
    assert len({c['id'] for c in thirties}) == len(thirties) and len({c['box']['y'] for c in thirties}) == len(thirties)
    assert 'Picked November 30' in final['observations'][2]['text']
    # ENTER is the Enter key; on a current link it activates the link the way a click would.
    assert actions[2]['value'] == 'Enter' and 'Refreshed at #refreshed' in final['observations'][3]['text']
    # An option is named by its value or its label, and the one named is the one chosen.
    assert 'Every: weekly' in final['observations'][4]['text'] and 'Every: monthly' in final['observations'][5]['text']
    # Two options share a label, one is disabled, one does not exist: none of them is substituted.
    assert actions[5]['error'].startswith('Several options match "Daily"')
    assert actions[6]['error'] == 'Option "Twice a day" is disabled'
    assert actions[7]['error'].startswith('No option has the label or value "yearly"; options: Daily, Every week')
    assert 'Every: monthly' in final['observations'][-1]['text']
    # The worker is told how to scroll a region and which keys press takes.
    assert 'give it as target' in prompts[0] and 'PageDown' in prompts[0]


def test_a_refused_action_tried_again_ends_the_goal(tmp_path, monkeypatch, site):
    steps = [lambda p: {'type': 'press', 'value': 'Enter'},
             lambda p: {'type': 'focus', 'target': control(p, 'Refresh')},
             # A different target is a different action, even with the same key.
             lambda p: {'type': 'press', 'target': menu(p), 'value': 'Enter'},
             lambda p: {'type': 'focus', 'target': control(p, 'Refresh')},
             # The same key in another spelling is the same refused action.
             lambda p: {'type': 'press', 'value': 'enter'},
             lambda p: {'type': 'focus', 'target': control(p, 'Refresh')}]
    final, prompts = run_worker(tmp_path, monkeypatch, site, steps)
    statuses = [a['status'] for a in final['actions']]
    assert statuses == ['policy_blocked', 'executed', 'policy_blocked', 'executed', 'policy_blocked'], statuses
    assert 'Press Enter was refused again in this goal' in final['error']
    assert 'link or button' in final['error']
    # The worker saw what had been refused before it tried again.
    later = json.loads(prompts[4].rsplit('\n', 1)[1])
    first, other = [r['action'] for r in later['refused_in_this_goal']]
    assert first == 'Press Enter' and other.startswith('Press Enter in «')
    assert 'refused_in_this_goal' not in json.loads(prompts[0].rsplit('\n', 1)[1])
