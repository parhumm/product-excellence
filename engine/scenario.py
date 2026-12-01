"""Deterministic execution of one ordered scenario, on a device or in a browser page.

Everything here is measurement: no AI, no storage and no release policy. The caller
supplies the adapter, a goal callback, an operator pause callback and one absolute
monotonic deadline that the whole run shares.
"""
import asyncio, json, sys, time
from . import store
from .contracts import EVENTS, ORACLES, WEB_ORACLES, one_operation
from .policy import allowed_url

# A hold aims for a sample every two seconds. Hierarchy dumps are slow on a busy device,
# so the real sample times are recorded and a longer blind stretch makes the hold unavailable.
CADENCE=2
GAP_TOLERANCE=6
POLL=1
VERDICT={True:'pass',False:'fail',None:'unavailable'}
# A text_match pattern runs in a child process that is killed at the deadline: a regular expression
# can backtrack for hours, and Python cannot interrupt one in progress.
SEARCH="import json,re,sys\nq=json.load(sys.stdin)\nm=re.search(q['pattern'],q['text'])\nprint(json.dumps(m and [m.start(),m.end()]))"
SEARCH_SECONDS=2

class ScenarioError(Exception):
    """The step could not be carried out. That is an execution failure, not an app defect."""

def oracle_kind(oracle):
    for key in ORACLES:
        if oracle.get(key) not in (None,''):return key
    raise ScenarioError('This check states no fact to establish')

def event_kind(event):
    chosen=one_operation([k for k in EVENTS if event.get(k) is not None])
    if not chosen:raise ScenarioError('This event performs no operation')
    return chosen[0]

def step_kind(step):
    for key in ('goal','manual','event','check','hold'):
        if step.get(key) not in (None,''):return key
    raise ScenarioError('This step does nothing')

def quote(value):return '"'+str(value)[:60]+'"'

def place(scope):
    """Where a scoped text fact is read, in the reader's words."""
    if not scope:return ''
    if scope.get('landmark'):return ' in the page <'+scope['landmark']+'>'
    if scope.get('heading'):return ' under the heading '+quote(scope['heading'])
    return ' in '+quote(scope['selector'])

def required_of(oracle):
    """Whether dependent steps wait on this one. Confirmed expectations are required unless the author said otherwise."""
    if not oracle:return False
    if oracle.get('policy','confirmed')=='unknown':return False
    return bool(oracle.get('required',True))

def requested(step):
    """The fact or action this step asks for, in the reader's words."""
    kind=step_kind(step)
    if kind=='goal':return 'Goal: '+step['goal']
    if kind=='manual':return 'Operator: '+step['manual']
    if kind=='event':
        event=step['event'];name=event_kind(event)
        if name=='route':
            change='Send connections directly' if event['route']=='direct' else 'Switch connections to the selected route'
            if event.get('speed'):change+=' and set the link to '+event['speed']
            if event.get('delay_ms') is not None:change+=f" with {event['delay_ms']} ms added delay"
            return change
        if name=='network':return {'wifi':'Switch to Wi-Fi','cellular':'Switch to mobile data','offline':'Take the device offline','restore':'Restore the network as it was'}[event['network']]
        if name=='speed':return 'Set the mobile link to '+event['speed']+(f" with {event['delay_ms']} ms added delay" if event.get('delay_ms') else '')
        if name=='delay_ms':return f"Add {event['delay_ms']} ms of network delay"
        if name=='wait':return f"Wait {event['wait']} s"
        if name=='kill':return 'Send the app to the background and let the system kill it'
        if name=='home':return 'Go to the home screen'
        if name=='back':return 'Go back'
        if name=='relaunch':return 'Start again'
        if name=='deep_link':return 'Open the link '+event['deep_link']
        return 'Open the notification saying '+quote(event['open_notification'])
    oracle=step[kind];name=oracle_kind(oracle)
    def title():
        t=oracle['title'];parts=[]
        if t.get('equals'):parts.append('is '+quote(t['equals']))
        if t.get('contains'):parts.append('contains '+quote(t['contains']))
        if t.get('max_length'):parts.append(f"is at most {t['max_length']} characters")
        return 'the page title '+' and '.join(parts)
    def jsonld():
        j=oracle['jsonld'];item='a JSON-LD '+j['type']
        if not j.get('field'):return item+(' is on the page' if j.get('present',True) else ' is not on the page')
        if j.get('equals'):return f"{item} has {j['field']} = {quote(j['equals'])}"
        return f"{item} {'has' if j.get('present',True) else 'has no'} {j['field']}"
    scope=place(oracle.get('in'))
    fact={'text':lambda:'the screen shows '+quote(oracle['text'])+scope,
          'text_absent':lambda:quote(oracle['text_absent'])+' is not on the screen'+scope,
          'text_match':lambda:'the screen shows text matching '+quote(oracle['text_match'])+scope,
          'title':title,'jsonld':jsonld,
          'meta':lambda:f"<meta {quote(oracle['meta']['name'])}> "+('contains '+quote(oracle['meta']['contains']) if oracle['meta'].get('contains') else 'is present'),
          'link':lambda:f"<link rel={quote(oracle['link']['rel'])}> "+('points to an address containing '+quote(oracle['link']['href_contains']) if oracle['link'].get('href_contains') else 'is present'),
          'href':lambda:'the link '+quote(oracle['href']['text'])+(' points to an address containing '+quote(oracle['href']['contains']) if oracle['href'].get('contains') else ' is on the page'),
          'screen':lambda:'the screen '+('is '+quote(oracle['screen']['equals']) if oracle['screen'].get('equals') else 'contains '+quote(oracle['screen']['contains'])),
          'playing':lambda:'playback is reported as '+('running' if oracle['playing'] else 'stopped'),
          'notification':lambda:'a notification saying '+quote(oracle['notification']['text'])+(' is posted' if oracle['notification'].get('present',True) else ' is gone'),
          'no_crash':lambda:'the app has not crashed'}[name]()
    if kind=='check':return f"Check within {oracle.get('within',10)} s that "+fact
    return f"Hold for {oracle['for']} s that "+fact

async def playback(device,oracle,memo):
    """MediaSession-reported playback. Projection cannot prove progress, so only reported updates do."""
    try:state=await device.media_state()
    except Exception as error:return None,{'observed':'Playback state unavailable: '+str(error)[:200]}
    if not state:return None,{'observed':'No MediaSession is reported for this package'}
    detail={'observed':'MediaSession reports '+state['state'],'media':state}
    if not oracle['playing']:
        # Stopped is a claim about the player, so only the player saying so establishes it.
        if state['state'] in ('paused','stopped'):return True,detail
        return (False,detail) if state['state']=='playing' else (None,detail)
    if state['state'] in ('paused','stopped'):return False,detail
    if state['state']!='playing':return None,detail
    if state['position'] is None or state['updated'] is None:
        return None,{**detail,'observed':'MediaSession reports playing without a position or an update time'}
    first=memo.get('media')
    if not first or first[0] is None or first[1] is None:memo['media']=first=(state['position'],state['updated'])
    if state['updated']>first[1] and state['position']!=first[0]:
        return True,{**detail,'observed':f"MediaSession-reported playback progress: position {first[0]} to {state['position']} over {state['updated']-first[1]} ms of device time"}
    return None,{**detail,'observed':'MediaSession reports playing, but it has reported no position update yet'}

async def posted(device,oracle):
    """Whether this package is showing a matching notification right now."""
    want=oracle['notification'];text=want['text'];expected=want.get('present',True)
    try:active=await device.notifications()
    except Exception as error:return None,{'observed':'Active notifications unavailable: '+str(error)[:200]}
    mine=[n for n in active if text in n['text'] and n['package']==device.app['package']]
    others=[n for n in active if text in n['text'] and n['package']!=device.app['package']]
    detail={'observed':f'{len(mine)} notification(s) from this app match'+(f' and {len(others)} from other apps' if others else ''),
            'matches':[n['key'] for n in mine]}
    return (bool(mine) if expected else not mine),detail

def extent(haystack,scope,cut):
    """How much text a fact was read from, and where, including that a long page was not read to its end."""
    where='text'+place(scope) if scope else 'page text'
    if not cut:return f'{len(haystack)} characters of {where}'
    total=f" of {cut['total']}" if cut.get('total') else ''
    return f"the first {cut['read']}{total} characters of {where}; the rest was not read"

def closest(haystack,wanted,shortest):
    """Where the longest piece of wanted, at least shortest long, first appears in haystack, as
    (position in haystack, position in wanted), or None. Each try is a C substring search, so a long
    repetitive page costs milliseconds where a pure-Python longest-match took seconds."""
    best=None;low,high=shortest,len(wanted)
    while low<=high:
        size=(low+high)//2
        hit=next(((at,i) for i in range(len(wanted)-size+1) if (at:=haystack.find(wanted[i:i+size]))>=0),None)
        if hit:best=hit;low=size+1
        else:high=size-1
    return best

def missing(wanted,haystack,scope,cut=None):
    """Why a text was not found, with the nearest stretch of text when there is one."""
    line=f'«{wanted[:200]}» not found in '+extent(haystack,scope,cut)
    # A short screen is shown whole; on a long one its top says nothing, so the nearest stretch is shown.
    if len(haystack.strip())<=300:return line+(f': «{" ".join(haystack.split())}»' if haystack.strip() else '')
    hit=closest(haystack,wanted,max(3,len(wanted)//3))
    if hit:
        start=max(0,hit[0]-hit[1]);line+=f'; closest: «{haystack[start:start+len(wanted)+20].strip()}»'
    return line

async def search(pattern,haystack):
    """Where pattern first matches haystack, as ((start, end) or None, ''), or (None, why it could not tell)."""
    try:child=await asyncio.create_subprocess_exec(sys.executable,'-I','-S','-c',SEARCH,stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    except OSError as error:return None,'The pattern could not be run: '+str(error)[:200]
    try:out,_=await asyncio.wait_for(child.communicate(json.dumps({'pattern':pattern,'text':haystack}).encode()),SEARCH_SECONDS)
    except asyncio.TimeoutError:return None,f'The pattern did not finish within {SEARCH_SECONDS} s on {len(haystack)} characters'
    finally:
        if child.returncode is None:
            child.kill();await child.wait()
    if child.returncode:return None,'The pattern could not be run'
    return json.loads(out),''

def found(wanted,haystack):
    at=haystack.find(wanted)
    return f'«{wanted[:200]}» found: «{haystack[max(0,at-60):at+len(wanted)+60].strip()}»'

def lookup(item,path):
    """Every value at a dotted path in one JSON-LD item; a list on the way is searched through."""
    values=[item]
    for key in path.split('.'):
        values=[v for value in values for v in (value if isinstance(value,list) else [value])]
        values=[v[key] for v in values if isinstance(v,dict) and key in v]
    return [v for value in values for v in (value if isinstance(value,list) else [value]) if v not in (None,'')]

def page_fact(kind,want,head):
    """Judge one head, link or structured-data fact the page measured."""
    if kind=='title':
        title=head.get('title','');observed=f'Title «{title}» ({len(title)} characters)'
        hit=(not want.get('equals') or title==want['equals']) and (not want.get('contains') or want['contains'] in title) and (not want.get('max_length') or len(title)<=want['max_length'])
        return hit,observed
    if kind=='meta':
        name=want['name'].lower();tags=[t for t in head.get('meta',[]) if name in ((t.get('name') or '').lower(),(t.get('property') or '').lower())]
        if not tags:return False,f'No <meta> named {want["name"]}'
        content=' | '.join(t.get('content') or '' for t in tags);observed=f'{want["name"]}: «{content[:400]}»'
        return (not want.get('contains') or any(want['contains'] in (t.get('content') or '') for t in tags)),observed
    if kind=='link':
        rel=want['rel'].lower();links=[l for l in head.get('link',[]) if rel in (l.get('rel') or '').lower().split()]
        if not links:return False,f'No <link rel="{want["rel"]}">'
        observed=f'rel={want["rel"]}: '+' | '.join(l.get('href') or '' for l in links)[:400]
        return (not want.get('href_contains') or any(want['href_contains'] in (l.get('href') or '') for l in links)),observed
    if kind=='href':
        anchors=head.get('anchors',[])
        if not anchors:return False,f'No link saying «{want["text"]}»'
        observed=' | '.join(f'«{a["text"][:80]}» → {a["href"]}' for a in anchors)[:400]
        return (not want.get('contains') or any(want['contains'] in a['href'] for a in anchors)),observed
    items=[i for i in head.get('jsonld',[]) if want['type'] in (i.get('@type') if isinstance(i.get('@type'),list) else [i.get('@type')])]
    if not items:
        if head.get('jsonld_errors'):return None,f"{head['jsonld_errors']} JSON-LD block(s) could not be parsed, so a missing {want['type']} is not established"
        types=sorted({str(t) for i in head.get('jsonld',[]) for t in (i.get('@type') if isinstance(i.get('@type'),list) else [i.get('@type')]) if t})
        return (not want.get('present',True) and not want.get('field')),f"No JSON-LD {want['type']}"+(f" (found: {', '.join(types)[:200]})" if types else '')
    if not want.get('field'):return want.get('present',True),f"{len(items)} JSON-LD {want['type']} item(s)"
    values=[v for i in items for v in lookup(i,want['field'])]
    observed=f"{want['type']}.{want['field']} = "+(' | '.join(str(v)[:200] for v in values) if values else 'absent')
    if want.get('equals'):return any(str(v)==want['equals'] for v in values),observed
    return bool(values)==want.get('present',True),observed

async def read(device,oracle,cursor,memo):
    """One sample of the requested fact: True, False, or None when the evidence does not say."""
    kind=oracle_kind(oracle)
    if kind=='no_crash':
        crash=device.crash_since(cursor)
        if crash is None:return None,{'observed':'No crash evidence is being collected'}
        if crash:return False,{'observed':crash[:2000]}
        return True,{'observed':'No attributable fatal exception or ANR'}
    if kind=='playing':return await playback(device,oracle,memo)
    if kind=='notification':return await posted(device,oracle)
    if kind in WEB_ORACLES:
        if not hasattr(device,'head'):return None,{'observed':'This fact is read from a web page'}
        try:head=await device.head(oracle['href']['text'] if kind=='href' else '')
        except Exception as error:return None,{'observed':'Page facts unavailable: '+str(error)[:200]}
        hit,observed=page_fact(kind,oracle[kind],head)
        return hit,{'activity':head.get('url',''),'observed':observed}
    scope=oracle.get('in')
    screen=await device.sample(scope) if scope else await device.sample()
    detail={'activity':screen.get('activity','')}
    if screen.get('error'):return None,{**detail,'observed':screen['error']}
    if kind=='screen':
        want=oracle['screen'];address=screen['activity']
        hit=(address==want['equals']) if want.get('equals') else (want['contains'] in address)
        return hit,{**detail,'observed':address}
    # Text lives in the app's own hierarchy. Another app in front means no evidence either way.
    if screen.get('package')!=device.app['package']:
        return None,{**detail,'observed':'Another app was in front: '+(screen.get('activity') or 'unknown')}
    if 'text' not in screen:return None,{**detail,'observed':'The screen hierarchy could not be read'}
    haystack=screen['text']+'\n'+screen.get('labels','')
    # Text past a read that stopped short was never seen: not finding it there proves nothing either way.
    cut=screen.get('cut')
    if kind=='text_match':
        pattern=oracle['text_match'];span,why=await search(pattern,haystack)
        if why:return None,{**detail,'observed':why}
        # A pattern can depend on what follows its match (an end anchor, a word boundary, a lookahead),
        # so on a read that stopped short even a match proves nothing.
        if span:return (None if cut else True),{**detail,'observed':f'«{haystack[span[0]:span[1]][:200]}» matches «{pattern}»'
                       +(f' in {extent(haystack,scope,cut)}; a pattern can depend on the text that follows' if cut else '')}
        return (None if cut else False),{**detail,'observed':f'Nothing matches «{pattern}» in '+extent(haystack,scope,cut)}
    wanted=oracle['text'] if kind=='text' else oracle['text_absent']
    present=wanted in haystack
    observed=(found(wanted,haystack) if present else missing(wanted,haystack,scope,cut))
    if cut and not present:return None,{**detail,'observed':observed}
    return (present if kind=='text' else not present),{**detail,'observed':observed}

def outcome(results,count):
    """The mission verdict a finished scenario earns, and the sentence that explains it."""
    # A goal that failed, or found the page short of its expectation, is never a successful scenario.
    blocking=[s for s in results if s['status'] in ('skipped','error') or (s['required'] and s['status'] in ('failed','unavailable'))
              or (s['kind']=='goal' and s['status']=='failed')]
    if blocking:return 'blocked',f"Step {blocking[0]['number']}: {blocking[0]['reason']}"
    return 'success',f'All {count} scenario steps finished and every required check passed'

class Scenario:
    def __init__(self,steps,device,*,notify,goal,deadline,pause=None):
        self.steps=steps;self.device=device;self.notify=notify;self.goal=goal;self.deadline=deadline;self.pause=pause
        self.results=[];self.cursor=device.log_cursor();self.stopped=''
        # Whether a step since the last goal may have changed the page, so the next goal must look again.
        self.stale=False

    def remaining(self):return self.deadline-time.monotonic()

    async def sleep(self,seconds):
        left=self.remaining()
        if seconds>left:
            await asyncio.sleep(max(0,left));raise ScenarioError('The run time limit arrived during this wait')
        await asyncio.sleep(seconds)

    async def run(self):
        for index,step in enumerate(self.steps):
            kind=step_kind(step);oracle=step.get(kind) if kind in ('check','hold') else None
            result={'index':index,'number':index+1,'name':step.get('name',''),'kind':kind,'requested':requested(step),
                    'oracle':oracle_kind(oracle) if oracle else 'expect' if step.get('expect') else '','policy':(oracle or {}).get('policy','confirmed'),
                    'severity':(oracle or {}).get('severity','P2'),'required':required_of(oracle),
                    'status':'pending','reason':'','samples':[],'evidence':[],'started_at':'','finished_at':'','elapsed_s':0}
            self.results.append(result)
            if self.stopped:result.update(status='skipped',reason=self.stopped);continue
            if self.remaining()<=0:
                self.stopped='The run reached its time limit';result.update(status='skipped',reason=self.stopped);continue
            result.update(status='running',started_at=store.now());began=time.monotonic()
            await self.notify(f"Step {index+1} · {result['requested']}")
            try:await self.dispatch(step,kind,result)
            except asyncio.CancelledError:
                result.update(status='skipped',reason='The run was stopped');raise
            except Exception as error:
                result.update(status='error',reason=str(error)[:500]);self.stopped=self.cause(result,'could not be carried out')
            result.update(finished_at=store.now(),elapsed_s=round(time.monotonic()-began,1))
            if kind!='goal':self.stale=True
            if result['status'] in ('failed','unavailable') and result['required']:
                self.stopped=self.cause(result,'is required and '+('failed' if result['status']=='failed' else 'could not be established'))
            await self.notify(f"Step {index+1} · {result['status']} · {result['reason']}",
                              'warning' if result['status'] in ('failed','error','unavailable') else 'info')
        return self.results

    def cause(self,result,what):
        """Why later steps are skipped, naming the step that stopped them."""
        return f"Step {result['number']}"+(f" «{result['name'][:80]}»" if result['name'] else '')+' '+what

    async def dispatch(self,step,kind,result):
        if kind=='goal':
            # A crash inside a goal must still be visible to a later no_crash check.
            self.cursor=self.device.log_cursor()
            # After an event, an operator step or a check the page may have moved, so the goal looks again first.
            outcome,reason,evidence=await self.goal(step['goal'],(step.get('until') or {}).get('text',''),
                                                     refresh=self.stale,expect=step.get('expect',''))
            self.stale=False
            result['evidence']=evidence;result['reason']=reason
            if step.get('expect'):result.update(expect=step['expect'],expectation={'success':'met'}.get(outcome,outcome if outcome in ('unmet','not_established') else ''))
            # An expectation the evidence could not show either way is a gap in what the scenario established, not a failure.
            result['status']='passed' if outcome=='success' else 'unavailable' if outcome=='not_established' else 'failed'
            # A page short of its expectation was still reached, so the steps after it still run.
            if outcome not in ('success','unmet','not_established'):self.stopped=self.cause(result,'did not reach its outcome')
            return
        if kind=='manual':
            if not self.pause:raise ScenarioError('Operator continuation is not configured on this console')
            await self.pause(result,step['manual'],step.get('timeout') or 300,step.get('ask',''))
            return
        if kind=='event':
            self.cursor=self.device.log_cursor()
            # An operation that established something says so; the rest only say it was applied.
            result.update(status='passed',reason=await self.apply(step['event'],result['number']) or 'Applied')
            return
        oracle=step[kind]
        if kind=='check':status,reason=await self.establish(oracle,oracle.get('within',10),result)
        else:status,reason=await self.maintain(oracle,oracle['for'],result)
        result.update(status=status,reason=reason)

    async def apply(self,event,number=None):
        name=event_kind(event)
        if name=='route':
            # The route first: shaping asked for alongside it describes the link this route runs over.
            established=await self.device.apply_route(event['route'],number,self.remaining())
            if event.get('speed') or event.get('delay_ms') is not None:
                await self.device.apply_speed(event.get('speed') or '',event.get('delay_ms'))
            return established
        elif name=='network':await self.device.apply_network(event['network'])
        elif name=='speed':await self.device.apply_speed(event['speed'],event.get('delay_ms'))
        elif name=='delay_ms':await self.device.apply_speed('',event['delay_ms'])
        elif name=='home':await self.device.home()
        elif name=='back':await self.device.back()
        elif name=='wait':await self.sleep(event['wait'])
        elif name=='relaunch':await self.device.relaunch()
        elif name=='kill':await self.device.background_kill()
        elif name=='deep_link':
            # Checked here, where every platform passes, so no device can open an off-scope link.
            if not allowed_url(event['deep_link'],self.device.mission):raise ScenarioError('This link is outside the hosts this mission may open: '+event['deep_link'][:120])
            await self.device.open_deep_link(event['deep_link'])
        else:await self.device.open_notification(event['open_notification'])

    def record(self,result,verdict,sample,elapsed):
        entry={'at':sample.get('at') or store.now(),'t':round(elapsed,1),'verdict':VERDICT[verdict],**sample}
        result['samples'].append(entry);return entry

    async def establish(self,oracle,window,result):
        """Eventually: one valid passing sample settles it; only a measured contradiction can fail it."""
        began=time.monotonic();end=began+min(window,max(0,self.remaining()));contradicted=None;memo={}
        while True:
            verdict,sample=await read(self.device,oracle,self.cursor,memo)
            entry=self.record(result,verdict,sample,time.monotonic()-began)
            if verdict is True:return 'passed',f'Established after {entry["t"]:.0f} s'
            if verdict is False:contradicted=entry
            left=end-time.monotonic()
            if left<=0 or self.remaining()<=0:break
            await asyncio.sleep(min(POLL,left))
        if contradicted:return 'failed',f'Measured {contradicted["observed"][:200]} and it had not changed after {window} s'
        return 'unavailable','No sample could establish this within '+str(window)+' s: '+result['samples'][-1]['observed'][:200]

    async def maintain(self,oracle,seconds,result):
        """Throughout: any valid contradiction fails, and blind stretches make it unavailable."""
        began=time.monotonic();end=began+seconds;valid=[];memo={}
        while True:
            verdict,sample=await read(self.device,oracle,self.cursor,memo)
            elapsed=time.monotonic()-began;entry=self.record(result,verdict,sample,elapsed)
            if verdict is False:return 'failed',f'Contradicted after {entry["t"]:.0f} s: {entry["observed"][:200]}'
            if verdict is True:valid.append(elapsed)
            left=end-time.monotonic()
            if left<=0 or self.remaining()<=0:break
            await asyncio.sleep(min(CADENCE,left))
        elapsed=time.monotonic()-began
        if not valid:return 'unavailable',f'No usable sample was captured across {elapsed:.0f} s: '+result['samples'][-1]['observed'][:200]
        if elapsed<seconds-1:return 'unavailable',f'Only {elapsed:.0f} s of the {seconds} s could be measured before the run time limit'
        marks=[0.0]+valid+[elapsed];gap=max(b-a for a,b in zip(marks,marks[1:]))
        if gap>GAP_TOLERANCE:return 'unavailable',f'Evidence was missing for {gap:.0f} s of the {seconds} s'
        return 'passed',f'Passed across {len(valid)} samples over {elapsed:.0f} s'
