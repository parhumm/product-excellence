"""A browser page wearing the surface engine/scenario.py already drives on a device.

Method names and return shapes match engine/android.py Device, so one interpreter runs
the same ordered scenario against a native app or a website.
"""
from . import store
from .scenario import ScenarioError

# Chromium's own throttling, as download Mbps, upload Mbps and added latency.
# This shapes the browser, not the link: it is configuration evidence, not throughput.
SPEEDS={'gsm':(0.014,0.014,650),'edge':(0.24,0.2,420),'umts':(0.384,0.128,200),'lte':(50,10,20),'full':(0,0,0)}

# How much page text one check reads. This bounds a substring test, not an AI prompt; a read that
# stops short says so, and a text it did not find there is unavailable, never absent.
TEXT_CAP=200_000
BODY=r"""(cap)=>{const t=document.body?document.body.innerText:'';return {text:t.slice(0,cap),total:t.length,cut:t.length>cap}}"""
# The text of one region: every landmark or selector match, or a heading's section up to the next
# heading of the same or a higher level. A region the page lacks says so instead of reading as empty.
REGION=r"""([scope,cap])=>{
  const LANDMARK={main:'main,[role=main]',header:'header,[role=banner]',footer:'footer,[role=contentinfo]',nav:'nav,[role=navigation]',aside:'aside,[role=complementary]'};
  if(!document.body)return {error:'The page has no body yet'};
  // Rendered, or display:contents (no box of its own) in a rendered parent; o adds the element's own CSS visibility,
  // which can override a hidden parent's. Its innerText is still the rendered text of its children.
  const VIS={visibilityProperty:true,checkVisibilityCSS:true},shown=(e,o)=>!e.checkVisibility||e.checkVisibility(o)||getComputedStyle(e).display==='contents'&&(!o||getComputedStyle(e).visibility==='visible')&&!!e.parentElement&&shown(e.parentElement);
  // Whitespace between blocks would otherwise leave blank and space-padded lines.
  const lines=t=>t.split('\n').map(l=>l.trim()).filter(Boolean).join('\n');
  const cut=(t,more)=>({text:t.slice(0,cap),total:more?null:t.length,cut:more||t.length>cap});
  if(scope.landmark||scope.selector){
    let found;
    try{found=[...document.querySelectorAll(scope.landmark?LANDMARK[scope.landmark]:scope.selector)]}
    catch(e){return {error:'Not a valid CSS selector: '+scope.selector}}
    found=found.filter(e=>!found.some(o=>o!==e&&o.contains(e)));
    if(!found.length)return {error:scope.landmark?'No <'+scope.landmark+'> region on this page':'Nothing on this page matches '+scope.selector};
    // innerText of a region that is not rendered is its raw source text, so it reads as nothing.
    return cut(lines(found.map(e=>shown(e)?e.innerText:'').join('\n')),false);
  }
  const clean=s=>(s||'').replace(/\s+/g,' ').trim(),want=clean(scope.heading);
  const headings=[...document.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')];
  const level=h=>+(h.getAttribute('aria-level')||(/^H[1-6]$/.test(h.tagName)?h.tagName[1]:2));
  const heading=headings.find(h=>clean(h.innerText)===want)||headings.find(h=>clean(h.innerText).includes(want));
  if(!heading)return {error:'No heading on this page says '+want};
  const end=headings.slice(headings.indexOf(heading)+1).find(h=>level(h)<=level(heading));
  const range=document.createRange();range.setStartAfter(heading);
  if(end)range.setEndBefore(end);else range.setEndAfter(document.body.lastChild||document.body);
  const block=e=>{while(e&&e!==document.body&&/^(inline|contents)/.test(getComputedStyle(e).display))e=e.parentElement;return e};
  const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT,{acceptNode:n=>{
    const p=n.parentElement;
    if(!p||p.closest('script,style,noscript,template')||!range.intersectsNode(n))return NodeFilter.FILTER_REJECT;
    return !shown(p,VIS)?NodeFilter.FILTER_REJECT:NodeFilter.FILTER_ACCEPT}});
  let text='',last=null,n=walker.nextNode();
  // Stopped at the cap with nodes left over: the section's full length is not known.
  for(;n&&text.length<cap;n=walker.nextNode()){
    const b=block(n.parentElement);if(last&&b!==last)text+='\n';last=b;text+=n.nodeValue.replace(/\s+/g,' ');
  }
  return cut(lines(text),!!n);
}"""
HEAD=r"""(linkText)=>{
  // Rendered, or display:contents (no box of its own) in a rendered parent; o adds the element's own CSS visibility,
  // which can override a hidden parent's. Its innerText is still the rendered text of its children.
  const VIS={visibilityProperty:true,checkVisibilityCSS:true},shown=(e,o)=>!e.checkVisibility||e.checkVisibility(o)||getComputedStyle(e).display==='contents'&&(!o||getComputedStyle(e).visibility==='visible')&&!!e.parentElement&&shown(e.parentElement);
  const meta=[...document.querySelectorAll('meta')].map(e=>({name:e.getAttribute('name')||e.getAttribute('http-equiv')||'',property:e.getAttribute('property')||'',content:e.getAttribute('content')||''})).filter(t=>t.name||t.property);
  const link=[...document.querySelectorAll('link[rel]')].map(e=>({rel:e.getAttribute('rel'),href:e.href}));
  const jsonld=[];let errors=0;
  const flat=v=>{if(Array.isArray(v))v.forEach(flat);else if(v&&typeof v==='object'){if(v['@type'])jsonld.push(v);if(v['@graph'])flat(v['@graph'])}};
  for(const s of document.querySelectorAll('script[type="application/ld+json"]')){try{flat(JSON.parse(s.textContent))}catch(e){errors++}}
  const clean=s=>(s||'').replace(/\s+/g,' ').trim(),want=clean(linkText);
  const anchors=want?[...document.querySelectorAll('a[href]')].filter(a=>shown(a,VIS)).map(a=>({text:clean(a.innerText||a.getAttribute('aria-label')),href:a.href})).filter(a=>a.text.includes(want)).sort((a,b)=>(b.text===want)-(a.text===want)).slice(0,10):[];
  return {url:location.href,title:document.title,meta,link,jsonld,jsonld_errors:errors,anchors};
}"""

class Browser:
    def __init__(self,page,context,cdp,profile,run,mission,hide,supplied,tabs,relay=None,faults=None):
        self.page=page;self.context=context;self.cdp=cdp;self.profile=profile
        self.run=run;self.mission=mission;self.hide=hide;self.supplied=supplied;self.tabs=tabs
        # The relay this context was pointed at, and the run's own list of requested faults.
        self.relay=relay;self.faults=faults if faults is not None else []
        # A page belongs to no package; the text oracle's "another app in front" guard never fires.
        self.app={'package':''}

    async def sample(self,scope=None):
        """One cheap read of what is in front: the page address and its readable text, or the text
        of one region of it. Never raises."""
        found={'at':store.now(),'activity':self.page.url,'package':'','labels':''}
        try:
            region=await self.page.evaluate(REGION,[scope,TEXT_CAP]) if scope else await self.page.evaluate(BODY,TEXT_CAP)
            if 'text' in region:
                found['text']=self.hide(region['text'])
                if region.get('cut'):found['cut']={'read':len(region['text']),'total':region.get('total')}
            else:found['error']=region['error']
        except Exception as error:found['error']='Page text unavailable: '+str(error)[:200]
        found['activity']=self.page.url
        return found

    async def head(self,link_text=''):
        """The page's title, meta and link tags, parsed JSON-LD and, when asked, the links that say link_text."""
        return self.hide(await self.page.evaluate(HEAD,link_text))

    def log_cursor(self):
        """Where the collected console stands now, so a later check only sees what followed it."""
        return len(self.run['console'])

    def crash_since(self,cursor):
        """On the web a crash is an uncaught page error; '' when there is none."""
        for entry in self.run['console'][cursor:]:
            if entry.get('kind')=='pageerror':return (entry.get('name','Error')+': '+entry.get('message',''))[:2000]
        return ''

    async def media_state(self):
        """The first media element that has loaded anything, in the shape a MediaSession sample has."""
        return await self.page.evaluate("""()=>{const el=document.querySelector('video,audio');
            if(!el||!el.readyState)return null;
            return {state:el.ended?'stopped':el.paused?'paused':'playing',position:Math.round(el.currentTime*1000),updated:Math.round(performance.now())}}""")

    async def notifications(self):
        """The notifications this page created through the Notification API, recorded by collect.js."""
        recorded=await self.page.evaluate("()=>((window.__pex&&window.__pex.notifications)||[]).map(n=>({title:n.title||'',body:n.body||''}))")
        return [{'key':str(i),'package':'','text':(n['title']+' '+n['body']).strip()} for i,n in enumerate(recorded)]

    async def open_notification(self,text):
        """Click the first recorded notification whose text matches, firing the page's own handler."""
        fired=await self.page.evaluate("""(text)=>{const list=(window.__pex&&window.__pex.notifications)||[];
            const hit=list.find(n=>((n.title||'')+' '+(n.body||'')).includes(text));
            if(!hit)return false;hit.dispatchEvent(new Event('click'));return true}""",text)
        if not fired:raise ScenarioError(f'This page has not created a notification saying "{text[:60]}"')

    def conditions(self,down,up,latency,offline=False):
        return {'offline':offline,'latency':latency,
                'downloadThroughput':down*125000 if down else -1,'uploadThroughput':up*125000 if up else -1}

    async def apply_route(self,route_id,step=None,budget=None):
        """Change the way out mid-run. The context was pointed at the relay, never at a route."""
        if not self.relay:raise ScenarioError('This run was not started with a relay, so it cannot change route')
        # Requested evidence whatever comes of it, so the switch is recorded before it is attempted.
        self.faults.append({'route':route_id})
        return await self.relay.switch(route_id,step,budget)

    async def apply_speed(self,speed='',delay_ms=None,record=True):
        if not self.cdp:raise ScenarioError('Link shaping in the browser needs Chromium')
        down,up,latency=SPEEDS[speed] if speed else (0,0,0)
        if record:self.faults.append({'speed':speed,'delay_ms':delay_ms})
        await self.cdp.send('Network.emulateNetworkConditions',self.conditions(down,up,latency+(delay_ms or 0)))

    async def apply_network(self,mode):
        """offline/restore switch the whole context; wifi and cellular are link shapes."""
        # One operation, one requested fault: the shape a transport switch applies is not a second one.
        self.faults.append({'network':mode})
        if mode=='offline':
            await self.context.set_offline(True)
            if self.cdp:await self.cdp.send('Network.emulateNetworkConditions',self.conditions(0,0,0,offline=True))
            return
        if mode=='restore':
            p=self.profile
            await self.context.set_offline(p['offline'])
            if self.cdp:await self.cdp.send('Network.emulateNetworkConditions',self.conditions(p['down_mbps'],p['up_mbps'],p['latency_ms'],offline=p['offline']))
            return
        await self.apply_speed('full' if mode=='wifi' else 'lte',record=False)

    async def home(self):
        """Another tab in front, so the page goes hidden the way a backgrounded app does."""
        # The runner closes any page it did not open; the None reserves this one before it exists.
        self.tabs.append(None)
        try:other=await self.context.new_page()
        finally:self.tabs.remove(None)
        self.tabs.append(other)
        await other.goto('about:blank');await other.bring_to_front()

    async def background_kill(self):
        """Drop the document: in-memory state is gone, cookies and storage stay."""
        await self.page.goto('about:blank')

    async def relaunch(self):
        await self.page.bring_to_front()
        if self.page.url in ('','about:blank'):await self.page.goto(self.mission['url'],wait_until='domcontentloaded')
        else:await self.page.reload(wait_until='domcontentloaded')

    async def back(self):
        await self.page.go_back(wait_until='domcontentloaded')

    async def open_deep_link(self,url):
        await self.page.goto(url,wait_until='domcontentloaded')

    # ponytail: the web recording is one video per context, so a pause cannot cut it the way
    # an Android screen recording is cut. Move to per-step context video if a secret ever needs hiding.
    async def stop_recording(self):pass
    async def start_recording(self):pass

    async def type_focused(self,value):
        """Type an operator-supplied value into the focused field. `supplied` keeps hide() scrubbing it."""
        self.supplied.append(value)
        await self.page.keyboard.type(value)
