"""Native filters, bounded pagination and selected detail retrieval for CCPC."""
import copy
import json
import math
import re
import time
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode, urlsplit

API = 'https://java.ccpc360.com/business-center-app-zxw-member/'
LIST = 'project-accurate/project-info-page'
FIELDS = ('id','title','provinceText','cityText','address','investmentAmount',
          'progressStageText','industryType','domainType','ownerEnterpriseName','publishDate','projectType')

class QueryFailure(Exception):
    def __init__(self, status, message, **diagnostics):
        self.result = {'status':status,'message':message}
        self.result.update(diagnostics)
        super().__init__(message)


ACCESS_ERRORS = {
    401: ('needs_login', '登录凭据已失效，请手动检查登录状态。'),
    403: ('access_denied', '网站拒绝访问此项内容，请核对账号权限。'),
    608: ('verification_required', '网站要求验证，请在专用 Chrome 中处理。'),
    429: ('rate_limited', '网站要求降低请求频率，请稍后继续。'),
}


def retry_delay(value):
    """Honor both Retry-After formats; use a one-minute local pause if absent."""
    try:
        if value and value.strip().isascii() and value.strip().isdigit():
            return max(1, int(value))
        until = parsedate_to_datetime(value)
        return max(1, math.ceil((until - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, TypeError, OverflowError, AttributeError):
        return 60

def flatten(nodes, path=(), kind='region'):
    result=[]
    for node in nodes or []:
        name=node.get('name') or node.get('label') or node.get('libraryName') or ''
        value=node.get('code') if kind=='region' else node.get('id')
        value=node.get('serviceKey',value) if kind=='stage' else value
        if name and value is not None:
            result.append({'name':name,'value':str(value),'path':list(path)+( [name]),
                           'available':node.get('user') is not False})
        result.extend(flatten(node.get('child') or node.get('children'),path+(name,),kind))
    return result

def resolve(values, options):
    codes=[]
    for value in values:
        hits=[x for x in options if value in (x['name'],x['value'],'/'.join(x['path']))]
        hits=[x for x in hits if x['available']]
        if len(hits)!=1:
            raise QueryFailure('invalid_filter',f'筛选项“{value}”不存在、不可用或有重名；请先调用 get_filter_options 获取完整路径。')
        codes.append(hits[0]['value'])
    return list(dict.fromkeys(codes))

def selected(row, includes, excludes):
    title=row.get('title') or ''
    if any(x in title for x in excludes): return 'excluded'
    if not includes or any(x in title for x in includes): return 'title_match'
    return 'needs_review'

def phone_values(text):
    return list(dict.fromkeys(re.findall(r'(?<!\d)(?:1[3-9]\d{9}|0\d{2,3}[- ]?\d{7,8})(?!\d)',text)))

class QueryMixin:
    def check_cooldown(self):
        remaining = math.ceil(getattr(self, '_retry_at', 0) - time.monotonic())
        if remaining > 0:
            raise QueryFailure('rate_limited', '请求仍在冷却期，请稍后继续。',
                               operation='cooldown', retry_after_seconds=remaining)

    def pace_request(self):
        self.check_cooldown()
        delay = getattr(self, '_next_request_at', 0) - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self._next_request_at = time.monotonic() + 2

    def access_error(self, http_status, payload, headers, operation):
        code = str(payload.get('code', '')) if isinstance(payload, dict) else ''
        business_code = int(code) if code in ('401', '403', '429', '608') else None
        signal = http_status if http_status in ACCESS_ERRORS else business_code
        if signal is None:
            return None
        status, message = ACCESS_ERRORS[signal]
        diagnostic = {'operation': operation, 'http_status': http_status}
        if business_code is not None:
            diagnostic['site_code'] = business_code
        if status == 'rate_limited':
            seconds = retry_delay(headers.get('retry-after'))
            self._retry_at = max(getattr(self, '_retry_at', 0), time.monotonic() + seconds)
            diagnostic['retry_after_seconds'] = seconds
        if status in ('needs_login', 'verification_required'):
            self._auth_until = 0
        return QueryFailure(status, message, **diagnostic)

    def notice_error(self, page, operation):
        # Match explicit site notices only, never a keyword in project content.
        notices = page.locator('.el-message:visible, .el-message-box:visible, [role="alert"]:visible')
        for notice in notices.all_inner_texts():
            if any(term in notice for term in ('操作过于频繁', '请求过于频繁', '访问过于频繁', '操作频繁，请', '请求频繁，请')):
                self._retry_at = max(getattr(self, '_retry_at', 0), time.monotonic() + 60)
                return QueryFailure('rate_limited', '网站提示操作频繁，已暂停查询。', operation=operation,
                                    source='website_notice', retry_after_seconds=60)
            if any(term in notice for term in ('请完成安全验证', '请先完成验证')):
                self._auth_until = 0
                return QueryFailure('verification_required', '请在专用 Chrome 中完成网站验证。',
                                    operation=operation, source='website_notice')
        return None

    def install_capture(self):
        if getattr(self,'_capture_context',None) is self.context: return
        self._capture_context=self.context
        self._auth_until = 0
        self._verification_page = None
        self._headers={}
        self._options={}
        self._candidates={}
        def capture(request):
            if urlsplit(request.url).hostname=='java.ccpc360.com':
                headers=request.all_headers()
                if headers.get('token'):
                    self._headers={k:v for k,v in headers.items()
                                   if k in ('token','commonchanne','commonchanneosname','commonchanneuafamily')}
        self.context.on('request',capture)

    def api(self, path, data=None, method='POST'):
        try:return self._api_unchecked(path,data,method)
        except QueryFailure:raise
        except Exception:raise QueryFailure('request_failed','请求未完成或响应无法解析，请检查网络后从返回游标继续。') from None

    def _api_unchecked(self, path, data=None, method='POST'):
        operation = 'search_page' if path.startswith(LIST + '?') else 'filter_options'
        self.pace_request()
        response=self.context.request.fetch(API+path,method=method,headers=self._headers,
                                             data=data if method!='GET' else None,timeout=45000)
        try:
            error = self.access_error(response.status, None, response.headers, operation)
            if error:
                raise error
            payload = response.json()
            error = self.access_error(response.status, payload, response.headers, operation)
            if error:
                raise error
        finally:
            response.dispose()
        if payload.get('success') is not True and payload.get('code') not in (0,200):
            raise QueryFailure('query_rejected','网站拒绝此请求，请检查账号权限或验证提示。')
        return payload.get('data')

    def options(self, kind, query=''):
        if kind not in self._options:
            if kind in ('region','industry'):
                path='api/area/tree' if kind=='region' else 'api/public/industry-tree'
                self._options[kind]=flatten(self.api(path,{}),kind=kind)
            else:
                self.pace_request()
                self.page.goto('https://vip.ccpc360.com/#/projectQuery/searchItems',timeout=45000)
                self.page.get_by_placeholder("支持输入多个关键词，以'，'隔开").first.wait_for(timeout=30000)
                self.page.wait_for_function('''() => {
                  const seen=new Set();let ready=false;
                  function walk(v){if(!v||seen.has(v))return;seen.add(v);
                    if(v.$options?.name==='searchItems')ready=(v.fromList||[]).some(f=>f.prop==='progressStageList'&&f.options?.length);
                    (v.$children||[]).forEach(walk);}
                  document.querySelectorAll('*').forEach(e=>{if(e.__vue__)walk(e.__vue__)});return ready;}''',timeout=20000)
                fields=self.page.evaluate('''() => {
                  const seen=new Set();let fields=[];
                  function walk(v){if(!v||seen.has(v))return;seen.add(v);
                    if(v.$options?.name==='searchItems')fields=v.fromList||[];
                    (v.$children||[]).forEach(walk);}
                  document.querySelectorAll('*').forEach(e=>{if(e.__vue__)walk(e.__vue__)});
                  return JSON.parse(JSON.stringify(fields));}''')
                mappings={'stage':'progressStageList','investment':'amountList','topic':'hotTopicsList','key_project':'keyTypes'}
                for option_kind,prop in mappings.items():
                    nodes=next((f.get('options',[]) for f in fields if f.get('prop')==prop),[])
                    def convert(items):
                        return [dict(x,id=x.get('value',x.get('id')),children=convert(x.get('children') or [])) for x in items]
                    self._options[option_kind]=flatten(convert(nodes),kind='stage' if option_kind=='stage' else 'industry')
        rows=self._options.get(kind,[])
        return [x for x in rows if not query or query in '/'.join(x['path']) or query==x['value']]

    def search_native(self, spec):
        body={'keywordTypeList':[0],'keywordType1List':[0],'keywordRelation':1,
              'keyword':spec['keyword'],'columnType':'0','excludeReference':int(spec['exclude_reference']),
              'onlyRelevanceZxc':0,'sort':{},'tabType':1,'preciseSearch':1}
        for kind,values,prop in [('region',spec['regions'],'provinceAreaCodeList'),
                                  ('industry',spec['industries'],'industryIdList'),
                                  ('stage',spec['stages'],'progressStageList'),
                                  ('investment',spec['investment_bands'],'amountList'),
                                  ('topic',spec['topics'],'hotTopicsList'),
                                  ('key_project',spec['key_projects'],'keyTypes')]:
            if values:
                codes=resolve(values,self.options(kind))
                body[prop]=[int(x) for x in codes] if kind=='investment' else codes
        # Match the site's explicit one-year default, while returning it to the caller.
        today=date.today()
        try:year_ago=today.replace(year=today.year-1)
        except ValueError:year_ago=today.replace(year=today.year-1,day=28)
        start=spec.get('start_date') or year_ago.isoformat()
        end=spec.get('end_date') or today.isoformat()
        body.update(startPublishDate=start,endPublishDate=end)
        accepted=[]; seen=set(); signatures=set(); pages=[]; excluded=[]; total=None
        stop='max_pages'; partial_error=None; resume_page=spec['start_page'];resume_offset=0
        for page in range(spec['start_page'],spec['start_page']+spec['max_pages']):
            try:
                data=self.api(LIST+'?'+urlencode({'pageNo':page,'pageSize':50}),body)
                if not isinstance(data,dict) or not isinstance(data.get('list'),list):
                    raise QueryFailure('unexpected_response','网站列表结构已变化。')
            except QueryFailure as exc:
                exc.result.update(operation='search_page', page=page)
                if not pages: raise
                partial_error=exc.result;stop='request_failed';break
            batch=data['list'];total=data.get('total',total)
            signature=tuple(str(r.get('id')) for r in batch)
            if signature and signature in signatures: stop='repeated_page';break
            signatures.add(signature);pages.append(page)
            for index,row in enumerate(batch):
                if page==spec['start_page'] and index<spec.get('start_offset',0):continue
                resume_page=page;resume_offset=index+1
                identity=str(row.get('id') or '')
                if not identity or identity in seen: continue
                seen.add(identity)
                match=selected(row,spec['title_include'],spec['title_exclude'])
                if match=='excluded':
                    excluded.append({'id':identity,'title':row.get('title'),'reason':'用户指定的标题排除词'})
                    continue
                self._candidates[identity]=copy.deepcopy(row)
                record={k:row.get(k) for k in FIELDS}
                record['id']=identity;record['screening']=match
                record['detail_available'] = row.get('projectType') == 0
                record['summary']=(row.get('content') or '')[:600]
                accepted.append(record)
                if len(accepted)>=spec['limit']: break
            if resume_offset>=len(batch):resume_page=page+1;resume_offset=0
            if len(accepted)>=spec['limit']:stop='limit';break
            # A short page may be server-side deduplication. Continue until empty or total boundary.
            if not batch or (isinstance(total,int) and page*50>=total):stop='exhausted';break
        return {'status':'partial' if partial_error else 'ok','native_filters':body,
                'total':total,'pages_fetched':pages,'next_page':resume_page if stop!='exhausted' else None,
                'next_offset':resume_offset if stop!='exhausted' else 0,
                'stop_reason':stop,'complete':stop=='exhausted','scanned_unique':len(seen),
                'returned':len(accepted),'projects':accepted,'excluded':excluded,'error':partial_error,
                'screening_note':'title_match 是标题线索；needs_review 不自动排除。先语义筛选，再按 ID 读取详情。'}

    def detail_native(self, ids, reveal_contacts, max_contact_views):
        missing=[x for x in ids if x not in self._candidates]
        if missing: return {'status':'unknown_candidates','project_ids':missing,'message':'请先搜索，将候选 ID 缓存在本次服务中。'}
        results=[];budget=max_contact_views
        batch_error = None
        pending = []
        for index, identity in enumerate(ids):
            row=self._candidates[identity]
            if row.get('projectType') != 0:
                results.append({'id': identity, 'title': row.get('title'),
                                'status': 'detail_unavailable',
                                'message': '当前工具仅读取拟在建项目详情；此候选仅提供列表信息。'})
                continue
            self.pace_request()
            detail=self.context.new_page();captured=[]
            blocked = None
            operation = 'project_detail'
            def response(r):
                nonlocal blocked
                if blocked or urlsplit(r.url).hostname != 'java.ccpc360.com':
                    return
                is_detail = '/project-accurate/details?' in r.url
                is_contact = 'getProjectEnterpriseLibraryAndcontactsAndProduct' in r.url
                if not (is_detail or is_contact or (operation == 'contact_view' and r.request.resource_type in ('xhr', 'fetch'))):
                    return
                label = 'contact_view' if is_contact or operation == 'contact_view' else 'project_detail'
                blocked = self.access_error(r.status, None, r.headers, label)
                if blocked:
                    return
                try:
                    payload = r.json()
                except Exception:
                    return
                blocked = self.access_error(r.status, payload, r.headers, label)
                if is_detail and isinstance(payload, dict):
                    captured.append((r.url, payload))
            detail.on('response',response)
            try:
                payload={'id':identity,'isTargetBusiness':0,'keyword':''}
                url='https://vip.ccpc360.com/#/track/company-project-info/'+quote(json.dumps(payload,separators=(',',':')),safe='')
                navigation = detail.goto(url,wait_until='domcontentloaded',timeout=45000)
                if navigation and not blocked:
                    blocked = self.access_error(navigation.status, None, navigation.headers, operation)
                if blocked:
                    raise blocked
                detail.get_by_text(row['title'],exact=False).first.wait_for(timeout=30000)
                detail.wait_for_function("() => document.body.innerText.includes('项目详情') && (document.body.innerText.includes('项目联系人') || document.body.innerText.includes('建设内容'))",timeout=30000)
                detail.wait_for_timeout(1200)
                if blocked:
                    raise blocked
                content=detail.locator('.app-main').inner_text() if detail.locator('.app-main').count() else detail.locator('body').inner_text()
                contacts=[];contact_state='not_listed';view_count=0
                names=detail.locator('.fullName')
                for i in range(names.count()):
                    try:
                        name=names.nth(i)
                        card=name.locator("xpath=ancestor::*[.//*[contains(@class,'people_item')] and count(.//span[contains(concat(' ',normalize-space(@class),' '),' fullName ')])=1][1]")
                        if not card.count(): continue
                        if reveal_contacts and budget>0:
                            buttons=card.get_by_role('button',name='点击查看',exact=True)
                            if buttons.count():
                                issue = blocked or self.notice_error(detail, operation)
                                if issue:
                                    raise issue
                                self.pace_request()
                                operation = 'contact_view'
                                buttons.first.click(timeout=10000);budget-=1;view_count+=1
                                detail.wait_for_timeout(700)
                                issue = blocked or self.notice_error(detail, operation)
                                if issue:
                                    raise issue
                                dialog=detail.locator('.el-message-box:visible')
                                if dialog.count():
                                    contact_state='confirmation_required';break
                        text=card.inner_text()
                        phones=phone_values(text)
                        contacts.append({'name':name.inner_text().strip(),'phones':phones,
                                         'status':'visible' if phones else 'masked_or_unavailable','text':text})
                    except QueryFailure:
                        raise
                    except Exception:
                        contacts.append({'status':'read_failed','phones':[]})
                if contacts and contact_state!='confirmation_required': contact_state='visible' if any(c['phones'] for c in contacts) else 'masked_or_unavailable'
                # Exclude site-header consultant and footer/recommendations from content.
                title_pos=content.find(row['title'])
                if title_pos>=0:content=content[title_pos:]
                raw_detail=next((p.get('data') for u,p in captured if '/project-accurate/details?' in u and p.get('code')==200),None)
                # Only publish real business detail fields, never encrypted contact blobs.
                fact={k:raw_detail.get(k) for k in ('content','introduceOutVO','provinceText','cityText','areaText','progressStageText','refAddress','locAddress')} if isinstance(raw_detail,dict) else None
                if fact is not None:
                    basic=raw_detail.get('temporaryLibrary') or {}
                    fact['basic']={k:basic.get(k) for k in ('originalTitle','projectCode','investmentAmount','publishDate','address',
                        'estimatedConstructionDate','estimatedClosingDate','projectNature','fundsPlace')}
                issue = blocked or self.notice_error(detail, operation)
                if issue:
                    raise issue
                results.append({'id':identity,'title':row['title'],'status':'ok','source_url':url,
                                'facts':fact,'page_text':content[:50000],'text_truncated':len(content)>50000,
                                'contacts':contacts,'contact_status':contact_state,'contact_views':view_count,
                                'warning':'页面 AI 工艺/采购预测及参考设备不是已确认事实。'})
            except Exception as exc:
                failure = blocked or (exc if isinstance(exc, QueryFailure) else None)
                if failure is None and not detail.is_closed():
                    try:
                        failure = self.notice_error(detail, operation)
                        login_visible = detail.locator('input[type="password"]').first.is_visible()
                    except Exception:
                        login_visible = False
                    if login_visible and failure is None:
                        self._auth_until = 0
                        failure = QueryFailure('needs_login', '详情页要求登录。', operation=operation)
                if failure:
                    batch_error = failure.result
                    if batch_error['status'] == 'verification_required':
                        self._verification_page = detail
                    results.append({'id': identity, **batch_error})
                    pending = ids[index + 1:]
                    break
                results.append({'id':identity,'status':'detail_failed','error_type':type(exc).__name__})
            finally:
                detail.remove_listener('response', response)
                if getattr(self, '_verification_page', None) is not detail:
                    detail.close()
        ok=sum(r['status']=='ok' for r in results)
        return {'status':'ok' if ok==len(results) else 'partial','projects':results,
                'error': batch_error, 'remaining_ids': pending, 'contact_views_used':max_contact_views-budget}
