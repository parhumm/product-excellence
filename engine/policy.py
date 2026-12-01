import re, ipaddress, socket, json, os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

SENSITIVE=re.compile(r'token|secret|password|authorization|cookie|session|api.?key|otp',re.I)
RISKY=re.compile(r'delete|remove account|confirm purchase|pay now|complete purchase|place order|publish|upload|send message|حذف|پرداخت|خرید|ارسال|انتشار|بارگذاری|تایید خرید|تأیید خرید',re.I)
def safe_url(url):
    try:
        u=urlsplit(url)
        return urlunsplit((u.scheme,u.netloc.split('@')[-1],u.path,urlencode([(k,'[REDACTED]' if SENSITIVE.search(k) else v) for k,v in parse_qsl(u.query)]),''))
    except Exception: return '[invalid URL]'
def is_measurement(value):
    # A number or an explicitly missing count; neither can carry a credential.
    return value is None or (isinstance(value,(int,float)) and not isinstance(value,bool))
def redact(value):
    # Counts such as input_tokens survive; an unknown count must not become a string.
    if isinstance(value,dict): return {k:(v if is_measurement(v) else '[REDACTED]') if SENSITIVE.search(k) else redact(v) for k,v in value.items()}
    if isinstance(value,list): return [redact(x) for x in value]
    if isinstance(value,str):
        value=re.sub(r'\bBearer\s+[\w.\-]+','Bearer [REDACTED]',value,flags=re.I)
        value=re.sub(r'([?&](?:token|access_token|session|key|password)=)[^&\s]+',r'\1[REDACTED]',value,flags=re.I)
        return value
    return value

PASSWORD_PLACEHOLDER='{{password}}'

def scrub(value,secret,placeholder=PASSWORD_PLACEHOLDER):
    # Reflections in structured evidence need the same protection as raw captures.
    if not secret:return value
    if isinstance(value,dict):return {k:scrub(v,secret,placeholder) for k,v in value.items()}
    if isinstance(value,list):return [scrub(v,secret,placeholder) for v in value]
    if isinstance(value,str):return value.replace(secret,placeholder)
    return value

def site_hosts(host):
    """A site redirects between its bare and its www host; both name the same site.
    An IP literal or a bare name has no such pair, so it stands alone."""
    h=(host or '').lower()
    if not h or '.' not in h:return {h}-{''}
    try:
        ipaddress.ip_address(h);return {h}
    except ValueError:pass
    bare=h[4:] if h.startswith('www.') else h
    return {bare,'www.'+bare}

def own_hosts(mission):
    """The hosts the mission is about. Findings are recorded only for these."""
    return set().union(*(site_hosts(h) for h in
        {urlsplit(mission['url']).hostname or '',*mission.get('allowed_domains',[])}))

def competitor_hosts(mission):
    # A benchmark opens each competitor's start URL.
    return set().union(set(),*(site_hosts(urlsplit(url).hostname) for url in mission.get('competitors',[])))

def allowed_hosts(mission):
    return own_hosts(mission)|competitor_hosts(mission)

LOCAL_SITES = Path(os.environ.get('PEX_DATA', Path(__file__).resolve().parent.parent/'data'))/'local-sites.json'
CONSOLE_PORTS = {8741, int(os.environ.get('PEX_PORT', '8741'))}

def origin(url):
    try:
        u=urlsplit(url)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password:return None
        port=u.port if u.port is not None else (443 if u.scheme=='https' else 80)
        if not 1<=port<=65535:return None
        return u.scheme,u.hostname.lower(),port
    except ValueError:return None

def approved_origins():
    """The exact origins approved on this machine; an unreadable or invalid file approves none."""
    try:
        entries=json.loads(LOCAL_SITES.read_text())
        if not isinstance(entries,list):return set()
        return {origin(e) for e in entries if isinstance(e,str) and (u:=urlsplit(e)).path in ('','/') and not u.query and not u.fragment}-{None}
    except (OSError,ValueError):return set()

def loopback_name(host):
    """localhost or a loopback address: no resolver can send the browser elsewhere for it."""
    if host=='localhost':return True
    try:return ipaddress.ip_address(host).is_loopback
    except ValueError:return False

def approved_local_site(url,mission):
    """Machine-local approval of exact origins; missions and imports cannot grant it. The mission's own
    origin must be approved. Another approved origin serves it too, such as a development API on its own
    port, when that origin is localhost or a loopback address: only the mission's own hostname is held
    to the address it was checked at, so a second approved hostname is not reached."""
    target,own=origin(url),origin(mission.get('url',''))
    if not target or not own or target[2] in CONSOLE_PORTS or own[2] in CONSOLE_PORTS:return False
    approved=approved_origins()
    return own in approved and target in approved and (target==own or loopback_name(target[1]))

def refusal(url,mission,found):
    """Why a request to a non-public address is refused, naming its origin and what would approve it."""
    target=origin(url)
    if not target:return 'Private address blocked'
    scheme,host,port=target
    name=f"{scheme}://{'['+host+']' if ':' in host else host}"+('' if port==(443 if scheme=='https' else 80) else f':{port}')
    if port in CONSOLE_PORTS:return f"{name} is this console's own port, which is never tested"
    try:local=bool(found) and all(ipaddress.ip_address(a.split('%')[0]).is_loopback for a in found)
    except ValueError:local=False
    if not local:return f'{name} resolves to a private network address. Only a loopback test origin can be approved, in {LOCAL_SITES}'
    if target!=origin(mission.get('url','')):
        if not approved_local_site(mission.get('url',''),mission):return f'{name} is a local site, reached only by a mission that starts on an approved local site'
        if not loopback_name(host):return f"{name} is a local hostname. Besides the mission's own origin, only localhost or a loopback address can be approved"
    return f'{name} is a local site that is not approved on this machine. Add "{name}" to {LOCAL_SITES} and start the run again'

def network_allowed(url,mission,addresses):
    """Approval reaches only loopback, never another private network or metadata service."""
    try:ips=[ipaddress.ip_address(a) for a in addresses]
    except ValueError:return False
    if not ips:return False
    if all(ip.is_global for ip in ips):return True
    if not all(ip.is_loopback for ip in ips):return False
    u=urlsplit(url)
    demo=u.hostname in ('127.0.0.1','localhost','::1') and allowed_url(url,mission)
    return demo or approved_local_site(url,mission)

def allowed_url(url, mission):
    try:
        u=urlsplit(url);port=u.port
    except ValueError:return False
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password: return False
    h=u.hostname.lower(); base=(urlsplit(mission['url']).hostname or '').lower()  # an Android mission may have no deep link
    # An exact approval may name a second loopback origin under another hostname, such as 127.0.0.1 beside localhost.
    if approved_local_site(url,mission):return True
    if h not in allowed_hosts(mission): return False
    if h in ('localhost','127.0.0.1','::1'):
        return base in ('localhost','127.0.0.1','::1') and port==urlsplit(mission['url']).port and (u.path=='/demo' or u.path.startswith('/demo/'))
    try:
        if not ipaddress.ip_address(h).is_global: return False
    except ValueError: pass
    return True

def credential_origin(url, mission):
    """Where the stored sign-in password may be typed: a page on the mission's own domains, never a
    competitor's, and on a local site only the mission's own origin: another scheme or port there is another service."""
    target,home=origin(url),origin(mission.get('url',''))
    if not target or target[1] not in own_hosts(mission):return False
    local=not home or loopback_name(home[1]) or loopback_name(target[1]) or approved_local_site(mission['url'],mission)
    return target==home or not local

def mutation_allowed(method, url, mission, operator_supplied=False):
    # A journey operates the website the way a person would, so the website's own form
    # submissions must reach it; so must they once the operator has typed a value into this
    # run, and for stored sign-in credentials on the mission's own domains. An audit, an
    # exploration and a benchmark stay read-only otherwise, and no mode ever lets a third
    # party — analytics included — be written to.
    if method in ('GET','HEAD','OPTIONS'): return True
    if not allowed_url(url,mission):return False
    if mission.get('mode')=='journey' or operator_supplied:return True
    return bool(mission.get('login_identifier')) and urlsplit(url).hostname.lower() in own_hosts(mission)

# Mistakes visitors make, each carried out as one action with no pause between its moves.
BURSTS={'repeat-click':('double-click',),'click-back':('click','back'),'click-reload':('click','reload'),'back-forward':('back','forward')}

def action_allowed(action, mission, target=None, controls=None):
    kind=action.get('type')
    if kind not in ('click','type','focus','select','forward','press','scroll','open','back','reload','wait','ask','choose','finish','burst'): return False,'Unsupported action'
    if kind=='burst':
        moves=BURSTS.get(action.get('value'))
        if not moves:return False,'burst value must be one of '+', '.join(BURSTS)
        if moves[0] not in ('click','double-click'):return True,''
        kind='click'  # a burst that clicks is held to every click check
    if kind=='choose':
        # A choice is only a choice when the screen really offers several ways on, each one a
        # control the operator can be shown and the worker can then actuate.
        ids={c['id'] for c in (controls or [])}
        if len({o for o in (action.get('options') or []) if o in ids})<2:
            return False,'choose needs options: the control ids of at least two ways to continue on this screen, such as pex-2 and pex-3'
    if kind=='open':
        # Models put the URL in either field; refuse with the field or host that was wrong.
        url=action.get('value') or action.get('target') or ''
        if not allowed_url(url,mission):
            hosts=', '.join(sorted(h for h in allowed_hosts(mission) if h))
            try:host=urlsplit(url).hostname
            except ValueError:host=''
            return False,(f'Navigation to {host} refused; allowed hosts: {hosts}' if host
                          else 'open needs an absolute http(s) URL in value, on an allowed host: '+hosts)
    if kind=='click' and RISKY.search((target or {}).get('text','')+' '+(target or {}).get('href','')): return False,'Payment, publication or destructive control blocked'
    if kind in ('click','type','focus','select','ask') and not target:return False,'Missing current target: target must be a control id from the current observation, such as pex-2, not a label or a value name'
    if kind=='ask':
        # The operator types the value into this field, so it has to be a field that takes typing.
        tag=target.get('tag') or ''
        if not (tag in ('input','textarea') or tag.endswith('EditText')) or target.get('input_type') in ('file','checkbox','radio','submit','button','image','range','color'):
            return False,'ask needs the text field that takes the value as its target'
    if kind=='type':
        if not target: return False,'Missing target'
        password_field=target.get('input_type')=='password'
        if action.get('value')==PASSWORD_PLACEHOLDER and not password_field:
            return False,PASSWORD_PLACEHOLDER+' may only be typed into a password field'
        if password_field and mission.get('login_identifier'):
            # The engine substitutes the stored password; the AI never handles it.
            if action.get('value')!=PASSWORD_PLACEHOLDER:
                return False,'Type exactly '+PASSWORD_PLACEHOLDER+' into the password field; the stored sign-in password is filled for you'
            return True,''
        if target.get('input_type') in ('password','file') or SENSITIVE.search(target.get('text','')): return False,'Return action ask with this field as target and a short name of the value in value; the operator supplies it. Never invent it.'
    if kind=='press':
        key=action.get('value')
        if key not in KEYS.values():return False,f'press value {key!r} is not a supported key; use one of '+', '.join(KEYS.values())
        if key in ('Enter','Space'):
            if activates(target):
                # A key that activates a link or button is a click by keyboard, so the click checks apply.
                if RISKY.search((target.get('text') or '')+' '+(target.get('href') or '')):return False,'Payment, publication or destructive control blocked'
            # Enter inside a search box is how many sites run a search, and some expose no submit control.
            elif not (key=='Enter' and (target or {}).get('input_type')=='search'):
                return False,f'{key} may submit a form, so it is pressed only on a current link or button given as target, or Enter in a search field'
    return True,''

# The keys press accepts, in the spelling the browser expects; a worker's ENTER or end means the same key.
KEYS={k.lower():k for k in ('Tab','Escape','ArrowDown','ArrowUp','ArrowLeft','ArrowRight','Home','End','PageUp','PageDown','Enter','Space')}
def key_name(value):
    return KEYS.get(str(value or '').strip().lower(),value)

def activates(target):
    """A current link or button: Enter or Space on it does what a click does, and submits no form field."""
    t=target or {}
    return ((t.get('tag')=='a' and bool(t.get('href'))) or t.get('tag')=='button'
            or (t.get('tag')=='input' and t.get('input_type') in ('button','submit')) or t.get('role') in ('button','link'))
