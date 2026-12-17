import asyncio, base64, hmac, ipaddress, os, re, socket
from pathlib import Path
from urllib.parse import urlsplit, unquote
from contextlib import asynccontextmanager

import httpx
import tinycss2
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from playwright.async_api import async_playwright, Error as BrowserError

ROOT = Path(__file__).parent
PASSWORD = os.getenv('LAB_PASSWORD', '')
SITE = os.getenv('APPROVED_URL', '').strip()
PROOF = os.getenv('SITE_VERIFICATION_TOKEN', '').strip()
DEMO = 'https://theme-demo.invalid/'
WIDTH, HEIGHT = 960, 600
lock = asyncio.Lock()
state = {}
THEMES = {
    'retro': 'body { background-color: #c0c0c0; color: #000080; font-family: monospace; } header, main, section, article, button { border-radius: 0; } button { background-color: #c0c0c0; color: #111; border: 2px outset #eeeeee; box-shadow: 2px 2px #333; } h1, h2 { color: #000080; font-family: monospace; }',
    'crt': 'body { background-color: #081b10; color: #9cffab; font-family: monospace; } header, main, section, article, button { background-color: #081b10; color: #9cffab; border-color: #4ea96a; border-radius: 0; } h1, h2 { color: #9cffab; text-shadow: 1px 1px #36784a; }',
    'arcade': 'body { background-color: #201039; color: #ffe28a; font-family: monospace; } header, main, section, article { background-color: #301753; color: #ffe28a; border-radius: 0; } button { background-color: #ff7dbb; color: #25143e; border: 3px solid #ffe28a; border-radius: 0; } h1, h2 { color: #ffe28a; }'
}
PROPS = set('color background-color font-family font-size font-weight font-style line-height letter-spacing text-align text-transform text-decoration border border-color border-style border-width border-radius box-shadow text-shadow outline outline-color outline-width outline-style opacity'.split())
VALUE = re.compile(r'^[a-zA-Z0-9 #.,%+\-()\s]+$')
SELECTOR = re.compile(r'^[a-zA-Z0-9_.*#,:>+~\-\s]+$')

def css_only(css):
    if not isinstance(css, str) or len(css) > 8000:
        raise ValueError('CSS must be text, up to 8,000 characters.')
    out = []
    for rule in tinycss2.parse_stylesheet(css, skip_comments=True, skip_whitespace=True):
        if rule.type != 'qualified-rule':
            raise ValueError('Only normal CSS selectors and rules are supported.')
        selector = tinycss2.serialize(rule.prelude).strip()
        if not selector or not SELECTOR.fullmatch(selector):
            raise ValueError('Unsupported CSS selector.')
        declarations = []
        for d in tinycss2.parse_declaration_list(rule.content, skip_comments=True, skip_whitespace=True):
            if d.type != 'declaration' or d.lower_name not in PROPS:
                raise ValueError('Only cosmetic CSS properties are supported (colors, fonts, borders, shadows).')
            value = tinycss2.serialize(d.value).strip()
            if not VALUE.fullmatch(value):
                raise ValueError('Unsupported CSS value.')
            for t in d.value:
                if t.type == 'function' and (t.lower_name not in ('rgb','rgba','hsl','hsla') or any(x.type not in ('number','percentage','whitespace','literal','dimension') for x in t.arguments)):
                    raise ValueError('Only color functions are supported.')
                if t.type not in ('function','ident','hash','number','percentage','dimension','whitespace','literal'):
                    raise ValueError('External resources and scripts are not allowed.')
            declarations.append(f'{d.lower_name}: {value}'+(' !important' if d.important else '')+';')
        out.append(selector+' { '+ ' '.join(declarations)+' }')
    return '\n'.join(out)

def origin(url):
    try:
        p = urlsplit(url)
        if p.scheme != 'https' or not p.hostname or p.username or p.password or p.port not in (None, 443): return None
        if not re.fullmatch(r'[a-zA-Z0-9.-]+', p.hostname): return None
        return 'https://' + p.hostname.lower()
    except ValueError:
        return None

async def public_dns(host):
    infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM), 5)
    if not infos or any(not ipaddress.ip_address(i[4][0]).is_global for i in infos):
        raise ValueError('Only public HTTPS origins are supported.')

async def verify_site():
    o = origin(SITE)
    if not o or not PROOF or len(PROOF) < 16 or o == origin(DEMO):
        raise ValueError('No verified external website is configured.')
    await public_dns(urlsplit(o).hostname)
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=8) as c:
        async with c.stream('GET', o+'/.well-known/bookmarklet-lab.txt') as r:
            if r.status_code != 200: raise ValueError('Website ownership verification failed.')
            content = bytearray()
            async for chunk in r.aiter_bytes():
                content.extend(chunk)
                if len(content) > 1024: raise ValueError('Verification file is too large.')
            if not hmac.compare_digest(bytes(content).strip(), PROOF.encode()):
                raise ValueError('Website ownership verification failed.')
    return o

async def shutdown_browser():
    for name in ('context','browser','pw'):
        obj = state.pop(name, None)
        if obj:
            try: await (obj.stop() if name == 'pw' else obj.close())
            except Exception: pass
    state.clear()

@asynccontextmanager
async def lifespan(app):
    yield
    await shutdown_browser()

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

@app.get('/')
async def home():
    return FileResponse(ROOT/'index.html', headers={'Cache-Control':'no-store', 'X-Content-Type-Options':'nosniff', 'Referrer-Policy':'no-referrer', 'X-Frame-Options':'DENY'})

@app.get('/health')
async def health():
    return {'ok':True}

async def guard_route(route):
    req = route.request
    if state.get('mode') == 'demo':
        if req.url == DEMO and req.method == 'GET':
            await route.fulfill(status=200, content_type='text/html', body=(ROOT/'demo.html').read_text())
        else: await route.abort()
        return
    if origin(req.url) != state.get('origin') or req.method not in ('GET','HEAD'):
        await route.abort(); return
    try:
        await public_dns(urlsplit(req.url).hostname)
        # Fetch only the verified origin. No redirects, credentials or writes.
        headers = {k:v for k,v in req.headers.items() if k.lower() in ('accept','accept-language','user-agent','referer')}
        async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=10) as c:
            async with c.stream(req.method, req.url, headers=headers) as r:
                if 300 <= r.status_code < 400: await route.abort(); return
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body.extend(chunk)
                    if len(body)>5_000_000: await route.abort(); return
                keep = {k:v for k,v in r.headers.items() if k.lower() in ('content-type','content-security-policy','x-content-type-options','cache-control','cross-origin-resource-policy')}
                await route.fulfill(status=r.status_code, headers=keep, body=bytes(body))
    except Exception:
        try: await route.abort()
        except Exception: pass

async def start(mode, target=None):
    verified = await verify_site() if mode == 'approved' else None
    if mode == 'approved':
        target = (target or SITE).strip()
        if origin(target) != verified:
            raise ValueError('Enter a URL on the verified website only.')
    await shutdown_browser()
    state['mode'] = mode; state['origin'] = verified
    pw = await async_playwright().start(); state['pw'] = pw
    opts = {'headless':True,'args':['--disable-dev-shm-usage','--disable-background-networking','--force-webrtc-ip-handling-policy=disable_non_proxied_udp']}
    if os.getenv('CHROMIUM_PATH'): opts['executable_path'] = os.environ['CHROMIUM_PATH']
    browser = await pw.chromium.launch(**opts); state['browser'] = browser
    context = await browser.new_context(viewport={'width':WIDTH,'height':HEIGHT}, device_scale_factor=1, accept_downloads=False, service_workers='block', offline=True)
    state['context'] = context
    await context.route('**/*', guard_route)
    await context.route_web_socket('**/*', lambda ws: ws.close())
    page = await context.new_page(); state['page'] = page
    page.set_default_timeout(7000)
    if mode == 'demo':
        await page.set_content((ROOT/'demo.html').read_text(), wait_until='domcontentloaded')
    else:
        await page.goto(target, wait_until='domcontentloaded', timeout=20000)

async def theme_page(page, css):
    # The CSS action only accepts validated cosmetic CSS.
    await page.evaluate('''() => document.getElementById('theme-lab-custom')?.remove()''')
    if css:
        tag = await page.add_style_tag(content=css)
        await tag.evaluate("el => el.id = 'theme-lab-custom'")
    state['css'] = css

async def snapshot():
    page = state['page']
    return {'image':'data:image/jpeg;base64,'+base64.b64encode(await page.screenshot(type='jpeg',quality=72,timeout=10000)).decode(), 'url':('Built-in demo' if state['mode']=='demo' else page.url), 'mode':state['mode'], 'message':state.pop('script_message',None)}

@app.post('/api/action')
async def action(request:Request):
    if not PASSWORD or len(PASSWORD)<12:
        raise HTTPException(503, 'Set LAB_PASSWORD to at least 12 characters in Render.')
    if not hmac.compare_digest(request.headers.get('x-lab-password','').encode(), PASSWORD.encode()):
        raise HTTPException(401,'Incorrect lab password.')
    raw = await request.body()
    if len(raw)>16000: raise HTTPException(413,'Request too large.')
    try: data = await request.json()
    except Exception: raise HTTPException(400,'Invalid JSON.')
    if not isinstance(data,dict): raise HTTPException(400,'Invalid request.')
    async with lock:
        try:
            cmd=data.get('action')
            if cmd=='open':
                mode=data.get('mode')
                if mode not in ('demo','approved'): raise ValueError('Select a configured site.')
                await start(mode, data.get('url'))
            else:
                page=state.get('page')
                if not page: raise ValueError('Open a site first.')
                old_url=page.url
                if cmd=='theme': await theme_page(page, css_only(THEMES.get(data.get('theme'), data.get('css',''))))
                elif cmd=='reset': await theme_page(page,'')
                elif cmd=='script':
                    code=data.get('code','')
                    if not isinstance(code,str) or not code.strip() or len(code)>10000:
                        raise ValueError('Enter JavaScript or a bookmarklet, up to 10,000 characters.')
                    code=code.strip()
                    if code.lower().startswith('javascript:'):
                        code=unquote(code[len('javascript:'):])
                    # Explicit owner-only test session, offline browser context and guarded requests.
                    # Evaluate in the page, never in the Python server or host UI.
                    try:
                        result=await asyncio.wait_for(page.evaluate('''async code => {
                            try {
                                const v=await (0,eval)(code);
                                return {ok:true, message: typeof v === 'undefined' ? 'Script completed.' : ['string','number','boolean','bigint'].includes(typeof v) ? String(v).slice(0,1000) : 'Script completed (object result).'};
                            } catch (e) { return {ok:false,message:String(e).slice(0,1000)}; }
                        }''',code),5)
                    except asyncio.TimeoutError:
                        await shutdown_browser()
                        raise ValueError('Script timed out. Browser closed; reopen the page.')
                    if not result['ok']:
                        raise ValueError(result['message'])
                    state['script_message']=result['message']
                elif cmd=='click':
                    x,y=int(data['x']),int(data['y'])
                    if not(0<=x<WIDTH and 0<=y<HEIGHT): raise ValueError('Click outside preview.')
                    await page.mouse.click(x,y)
                elif cmd=='scroll': await page.mouse.wheel(0,max(-600,min(600,int(data['delta']))))
                elif cmd=='key':
                    if state['mode']!='demo': raise ValueError('Typing is available only in the demo. Do not enter credentials.')
                    key=data.get('key','')
                    if key in ('Backspace','Enter','Tab','ArrowUp','ArrowDown','ArrowLeft','ArrowRight'): await page.keyboard.press(key)
                    elif isinstance(key,str) and len(key)==1: await page.keyboard.insert_text(key)
                    else: raise ValueError('Unsupported key.')
                elif cmd!='refresh': raise ValueError('Unknown action.')
                if page.url!=old_url and state.get('css'): await theme_page(page,state['css'])
            await asyncio.sleep(.15)
            return JSONResponse(await snapshot(),headers={'Cache-Control':'no-store'})
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(400,str(e))
        except (BrowserError, asyncio.TimeoutError, httpx.HTTPError, OSError):
            await shutdown_browser()
            raise HTTPException(502,'Browser or network error. Reopen the demo. The host may be low on memory.')
