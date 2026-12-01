"""The control map, checked in a real browser: it is the only place observe.js runs."""
import pathlib

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1].joinpath('engine/observe.js').read_text()


@pytest.mark.asyncio
async def test_focusable_nested_report_can_scroll_with_the_keyboard():
    playwright = pytest.importorskip('playwright.async_api')
    async with playwright.async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            page = await browser.new_page()
            await page.set_content('<div tabindex="0" aria-label="Access Log" style="height:150px;overflow:auto">'
                                   '<p style="height:900px">Real report rows</p></div><div style="height:1500px"></div>')
            controls = (await page.evaluate(SCRIPT))['controls']
            report = next(c for c in controls if c['text'] == 'Access Log')
            assert report['role'] == '' and report['tag'] == 'div'
            target = page.locator(f'[data-pex-id="{report["id"]}"]')
            await target.focus()
            await target.press('End')
            await page.wait_for_function('document.querySelector("[tabindex]").scrollTop > 0')
            assert await page.evaluate('scrollY') == 0
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_visible_controls_and_native_labels_survive_a_long_page():
    playwright = pytest.importorskip('playwright.async_api')
    async with playwright.async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            page = await browser.new_page()
            await page.set_content(''.join(f'<p><a href="#">Report {i}</a></p>' for i in range(200)) +
                                   '<div style="position:fixed;bottom:0;background:white"><label>Start date<input type="date"></label><button>Apply</button></div>')
            controls = (await page.evaluate(SCRIPT))['controls']
            assert len(controls) == 120
            by_label = {c['text']: c for c in controls}
            assert by_label['Apply']['tag'] == 'button'
            assert by_label['Start date']['input_type'] == 'date'
            assert 'Report 0' in by_label
        finally:
            await browser.close()


@pytest.mark.asyncio
async def test_control_ids_remain_unambiguous_after_controls_hide_or_are_cloned():
    playwright = pytest.importorskip('playwright.async_api')
    async with playwright.async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            page = await browser.new_page()
            await page.set_content('<button id="old">Old</button><button id="current" onclick="this.textContent=\'Clicked\'">Current</button>')
            await page.evaluate(SCRIPT)
            await page.locator('#old').evaluate('(e)=>e.hidden=true')
            controls = (await page.evaluate(SCRIPT))['controls']
            assert len(controls) == 1
            target = page.locator(f'[data-pex-id="{controls[0]["id"]}"]')
            assert await target.count() == 1
            await target.click()
            assert await page.locator('#current').inner_text() == 'Clicked'
            await page.locator('#current').evaluate('(e)=>document.body.append(e.cloneNode(true))')
            controls = (await page.evaluate(SCRIPT))['controls']
            assert len(controls) == 2
            for control in controls:
                assert await page.locator(f'[data-pex-id="{control["id"]}"]').count() == 1
            assert await page.locator('#old').get_attribute('data-pex-id') is None
            await page.evaluate('document.body.remove()')
            empty = await page.evaluate(SCRIPT)
            assert empty['text'] == '' and empty['controls'] == []
            assert empty['metadata']['body_present'] is False
        finally:
            await browser.close()

# A captcha checkbox as sites really build one: a div with a role, labelled by a sibling that
# also carries a ticking countdown. The second row is the same widget left over from a previous
# screen, still in the DOM but painted under the app, so no click could ever reach it.
PAGE = """<!doctype html><meta charset="utf-8"><body style="margin:0">
<div class="row"><div id="cb" role="checkbox" aria-checked="false" tabindex="0" style="width:24px;height:24px"><span></span></div>
<span style="display:block">I am not a robot</span><span style="display:block">expires in 117 seconds</span></div>
<div style="position:relative;height:60px">
 <div id="stale" role="checkbox" tabindex="0" style="position:absolute;top:0;left:0;width:24px;height:24px"></div>
 <div id="app" style="position:absolute;top:0;left:0;width:300px;height:60px;background:#fff"></div>
</div>
<button>Continue</button>
<a href="https://example.com/">Home</a>
<input id="phone" value="0912">
</body>"""


@pytest.mark.asyncio
async def test_a_div_built_widget_is_actionable_and_carries_its_sibling_label():
    playwright = pytest.importorskip('playwright.async_api')
    try:
        async with playwright.async_playwright() as p:
            browser = await p.chromium.launch()
            page = await (await browser.new_context()).new_page()
            await page.set_content(PAGE)
            controls = (await page.evaluate(SCRIPT))['controls']
            await browser.close()
    except Exception as e:  # no browser binary on this machine
        pytest.skip(f'chromium unavailable: {e}')

    boxes = [c for c in controls if c['role'] == 'checkbox']
    assert boxes, 'a div with role=checkbox must be actionable, or a captcha cannot be cleared'
    # The covered leftover is not offered: clicking it could only time out.
    assert len(boxes) == 1, f'a covered control must not reach the worker: {boxes}'
    # The label is the row's first line, so a countdown cannot rename the control every second.
    assert boxes[0]['text'] == 'I am not a robot'
    # The ordinary controls keep the names they always had, and only real fields report filled.
    named = {c['text']: c for c in controls}
    assert named['Continue']['tag'] == 'button' and named['Continue']['filled'] is False
    assert named['Home']['href'] == 'https://example.com/'
    field = next(c for c in controls if c['tag'] == 'input')
    assert field['filled'] is True and '0912' not in str(field), 'the flag travels, the value never does'


# A page as a site ships one: a head worth checking, structured data in a graph, a broken block,
# sections under headings, landmarks, hidden text, and a service worker it registers on load.
SITE = """<!doctype html><html><head><meta charset="utf-8"><title>Atomic Habits — Shop</title>
<meta name="description" content="Tiny changes"><meta property="og:type" content="book">
<link rel="canonical" href="https://example.test/book/atomic">
<script type="application/ld+json">{"@graph":[{"@type":"Book","name":"Atomic Habits","author":{"@type":"Person","name":"James Clear"}}]}</script>
<script type="application/ld+json">{broken</script>
<script type="application/ld+json">{"@graph":{"@type":"Offer","price":"9"}}</script></head>
<body><header>Shop header</header><main><h2>Details</h2><p>Hardcover, <b>320</b> pages<span style="display:contents">, signed</span><span style="display:contents;visibility:hidden"> by hand</span></p><p hidden>secret draft</p><p style="visibility:hidden">invisible draft<span style="display:contents;visibility:visible">shown anyway</span></p>
<h3>Format</h3><p>Paperback too</p><h2>Reviews</h2><p>Five stars</p></main><aside>Related: Deep Work</aside><section id="plan" style="display:contents"><p>Paid plan</p><p hidden>Free plan</p></section><footer hidden>Hidden footer</footer>
<a href="/buy/hidden" hidden>Buy now</a><a href="/buy/atomic">Buy now</a><a href="/buy/contents" style="display:contents">Buy now<span hidden> later</span></a><span style="display:contents"><a href="/buy/gift">Buy now as a gift</a></span><a href="/buy/other">Buy now for a friend</a>
<script>navigator.serviceWorker.register('/sw.js').then(reg=>{document.body.dataset.sw=String(reg.waiting===null)})</script></body></html>"""


@pytest.mark.asyncio
async def test_regions_head_facts_and_a_blocked_service_worker_in_a_real_browser():
    playwright = pytest.importorskip('playwright.async_api')
    from engine.web import HEAD, REGION, TEXT_CAP
    collect = pathlib.Path(__file__).resolve().parents[1].joinpath('engine/collect.js')
    async with playwright.async_playwright() as p:
        try:
            browser = await p.chromium.launch()
        except playwright.Error as e:  # no browser binary on this machine
            pytest.skip(f'chromium unavailable: {e}')
        context = await browser.new_context(service_workers='block')
        await context.add_init_script(path=str(collect))
        page = await context.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        await page.route('https://example.test/**', lambda r: r.fulfill(body=SITE, content_type='text/html'))
        await page.goto('https://example.test/book/atomic')
        await page.wait_for_function('document.body.dataset.sw')
        details = await page.evaluate(REGION, [{'heading': 'Details'}, TEXT_CAP])
        main = await page.evaluate(REGION, [{'landmark': 'main'}, TEXT_CAP])
        missing = await page.evaluate(REGION, [{'landmark': 'nav'}, TEXT_CAP])
        hidden = await page.evaluate(REGION, [{'landmark': 'footer'}, TEXT_CAP])
        contents = await page.evaluate(REGION, [{'selector': '#plan'}, TEXT_CAP])
        invalid = await page.evaluate(REGION, [{'selector': 'p[['}, TEXT_CAP])
        head = await page.evaluate(HEAD, 'Buy now')
        blocked = await page.evaluate('window.__pex.service_workers_blocked')
        worker = await page.evaluate('document.body.dataset.sw')
        await browser.close()

    # A section runs to the next heading of its own level, so a subsection stays in and hidden text stays out.
    assert details['text'].split('\n') == ['Hardcover, 320 pages, signed', 'shown anyway', 'Format', 'Paperback too']
    assert 'Five stars' in main['text'] and 'Deep Work' not in main['text']
    # A region that is there but not rendered reads as nothing, not as its source text.
    assert hidden == {'text': '', 'total': 0, 'cut': False}
    # display:contents has no box of its own, but what it holds is on screen.
    assert contents == {'text': 'Paid plan', 'total': 9, 'cut': False}
    assert missing == {'error': 'No <nav> region on this page'} and invalid['error'].startswith('Not a valid CSS selector')
    assert head['title'] == 'Atomic Habits — Shop' and {'name': 'description', 'property': '', 'content': 'Tiny changes'} in head['meta']
    assert {'rel': 'canonical', 'href': 'https://example.test/book/atomic'} in head['link']
    assert [i['@type'] for i in head['jsonld']] == ['Book', 'Offer'] and head['jsonld_errors'] == 1
    # A hidden link is not a link a person can follow. The exact text is listed first, and every address is absolute.
    assert [(a['text'], a['href'][len('https://example.test'):]) for a in head['anchors']] == [
        ('Buy now', '/buy/atomic'), ('Buy now', '/buy/contents'), ('Buy now as a gift', '/buy/gift'), ('Buy now for a friend', '/buy/other')]
    # The site's own registration code ran on its normal path: no error, no worker, one attempt counted.
    assert errors == [] and worker == 'true' and blocked == 1


# A long legal page: the old wording sits past the first 15,000 characters, in <main> and under a heading.
LONG = ('<!doctype html><meta charset="utf-8"><body><main><h2>Terms</h2>'
        + '<p>Plain clause about how the service is used.</p>' * 400 + '<p>FORBIDDEN wording</p></main></body>')


@pytest.mark.asyncio
async def test_a_long_page_is_read_past_the_old_cut_and_a_short_read_never_proves_absence(monkeypatch):
    playwright = pytest.importorskip('playwright.async_api')
    import time
    from engine import scenario, web
    from engine.contracts import Step
    async def quiet(message, kind='info'): pass
    steps = [{'check': {'text_absent': 'FORBIDDEN', 'within': 1, 'required': False, **extra}}
             for extra in ({}, {'in': 'main'}, {'in': {'heading': 'Terms'}}, {'in': {'selector': 'main p'}})]
    async with playwright.async_playwright() as p:
        try:
            browser = await p.chromium.launch()
        except playwright.Error as e:  # no browser binary on this machine
            pytest.skip(f'chromium unavailable: {e}')
        page = await browser.new_page()
        await page.set_content(LONG)
        device = web.Browser(page, None, None, {}, {'console': []}, {}, str, [], [])
        async def play():
            script = scenario.Scenario([Step.model_validate(s).model_dump() for s in steps], device, notify=quiet,
                                       goal=None, deadline=time.monotonic() + 30)
            return await script.run()
        whole = await play()
        monkeypatch.setattr(web, 'TEXT_CAP', 1000)
        short = await play()
        await browser.close()
    assert len(LONG) > 15000
    # Every way of reading reaches the end of the page, so the old wording is found.
    assert [r['status'] for r in whole] == ['failed'] * 4
    # Cut short, none of them can say the wording is gone, and each says how much it read.
    assert [r['status'] for r in short] == ['unavailable'] * 4
    assert 'not found in the first 1000 of ' in short[0]['reason'] and 'the rest was not read' in short[0]['reason']
    assert 'not found in the first 1000 characters of text under the heading "Terms"; the rest was not read' in short[2]['reason']


# Day cells as many date pickers draw them: a table whose parent handles the click, only the cursor
# saying a cell can be picked. Around them, the shapes the collector must not turn into extra controls.
CELLS = """<!doctype html><meta charset="utf-8"><style>.day{cursor:pointer}.gone{cursor:not-allowed}</style><body style="margin:0">
<table id="month"><tr><td class="day">30</td><td class="day" aria-disabled="true">31</td><td class="gone">1</td>
<td class="day"><span>2</span></td><td class="day" aria-label="3 December, today">3</td></tr></table>
<div style="cursor:pointer" id="card"><a href="/item">Open item</a> and its description</div>
<div style="cursor:pointer"><span>Nested</span> <b>pointer text</b></div>
<svg width="60" height="60"><rect style="cursor:pointer" aria-label="Region" width="60" height="60"></rect></svg>
<div style="cursor:pointer;width:40px;height:20px"></div>
<label style="cursor:pointer">Remember me <input type="checkbox"></label>
<script>document.getElementById('month').onclick=e=>document.body.dataset.picked=e.target.closest('td').textContent</script>
</body>"""


@pytest.mark.asyncio
async def test_pointer_styled_cells_become_controls_and_their_ids_do_not_outlive_them():
    playwright = pytest.importorskip('playwright.async_api')
    async with playwright.async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            page = await browser.new_page()
            await page.set_content(CELLS)
            controls = (await page.evaluate(SCRIPT))['controls']
            named = {c['text']: c for c in controls}
            # One control per cell, named by its own text or label; a disabled day says so; a not-allowed day is left out.
            assert {'30', '31', '2', '3 December, today'} <= set(named) and '1' not in named
            assert named['31']['disabled'] is True and named['30']['disabled'] is False
            assert named['30']['tag'] == 'td' and named['30']['role'] == ''
            # A box holding a link is the link's, a pointer area inherits nothing to list twice, and an unnamed
            # box, an SVG shape and a label whose field is already listed are not controls of their own.
            assert 'Open item' in named and not any('description' in t for t in named)
            assert [t for t in named if 'pointer text' in t] == ['Nested pointer text']
            assert 'Region' not in named and not any(c['tag'] in ('rect', 'svg', 'label') for c in controls)
            assert sum(c['tag'] == 'input' for c in controls) == 1
            await page.locator(f'[data-pex-id="{named["2"]["id"]}"]').click()
            assert await page.evaluate('document.body.dataset.picked') == '2'
            # The next month replaces the cells: the old IDs point at nothing until the page is observed again.
            await page.evaluate('document.getElementById("month").innerHTML=\'<tr><td class="day">30</td><td class="day">1</td></tr>\'')
            assert await page.locator(f'[data-pex-id="{named["30"]["id"]}"]').count() == 0
            fresh = (await page.evaluate(SCRIPT))['controls']
            day = next(c for c in fresh if c['text'] == '1')
            assert await page.locator(f'[data-pex-id="{day["id"]}"]').count() == 1
            # A page with thousands of plain elements is still observed promptly.
            await page.set_content('<div>' + '<p><span>row</span> <i>cell</i></p>' * 4000 + '</div>')
            took = await page.evaluate(f'(()=>{{const t=performance.now();({SCRIPT})();return performance.now()-t}})()')
            assert took < 1500, took
        finally:
            await browser.close()
