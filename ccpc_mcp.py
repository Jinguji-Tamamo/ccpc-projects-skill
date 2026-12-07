"""Local stdio MCP server. Authentication material never leaves the browser profile."""
import asyncio
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from project_query import QueryMixin, QueryFailure

class BrowserService(QueryMixin):
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.playwright = self.context = self.page = None
        self.root = Path(os.environ.get('CCPC_DATA_DIR', str(Path.home() / '.ccpc-projects'))).resolve()

    async def call(self, action, *args):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.pool, self.execute, action, *args)

    def ensure_browser(self):
        if self.context is not None:
            try:
                if self.page.is_closed():
                    self.page = self.context.new_page()
                return
            except Exception:
                self.close()
        from playwright.sync_api import sync_playwright
        self.root.mkdir(parents=True, exist_ok=True)
        self.playwright = sync_playwright().start()
        self.context = self.playwright.chromium.launch_persistent_context(
            str(self.root / 'private_profile'), channel='chrome', headless=False,
            viewport={'width': 1440, 'height': 1000})
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()

    def session_status(self, force=False):
        from playwright.sync_api import TimeoutError
        self.check_cooldown()
        if self.page.locator('input[type="password"]').first.is_visible():
            self._auth_until = 0
            return {'status': 'needs_login', 'operation': 'check_login', 'message': '请在专用 Chrome 中手动登录。'}
        if not force and time.monotonic() < getattr(self, '_auth_until', 0):
            return {'status': 'authenticated'}
        self._auth_until = 0
        self.pace_request()
        response = self.page.goto('https://vip.ccpc360.com/#/dashboard', wait_until='domcontentloaded', timeout=45000)
        if response:
            error = self.access_error(response.status, None, response.headers, 'check_login')
            if error:
                raise error
        try:
            self.page.get_by_text('数据更新至', exact=False).first.wait_for(timeout=15000)
            self._auth_until = time.monotonic() + 120
            return {'status': 'authenticated'}
        except TimeoutError:
            # A visible password input confirms a login screen. A slow/changed page does not.
            issue = self.notice_error(self.page, 'check_login')
            if issue:
                raise issue
            if self.page.locator('input[type="password"]').first.is_visible():
                return {'status': 'needs_login', 'message': '请调用 open_login，由用户在专用 Chrome 中手动登录。'}
            return {'status': 'unknown', 'message': '未能确认登录状态，请检查网络或打开登录窗口查看页面。'}

    def execute(self, action, *args):
        try:
            if action == 'close':
                self.close()
                return {'status': 'closed'}
            self.ensure_browser()
            self.install_capture()
            if action == 'check':
                verification = self._verification_page
                if verification is not None and not verification.is_closed():
                    issue = self.notice_error(verification, 'project_detail')
                    if issue:
                        return issue.result
                state = self.session_status(force=True)
                if verification is not None and state['status'] in ('authenticated', 'needs_login'):
                    if not verification.is_closed():
                        verification.close()
                    self._verification_page = None
                return state
            if action == 'login':
                # Do not reload a login page while the user may be typing.
                verification = self._verification_page
                if verification is not None and not verification.is_closed():
                    verification.bring_to_front()
                    return {'status': 'waiting_for_user', 'message': '请在当前详情页处理网站验证，完成后调用 check_login。'}
                if 'ccpc360.com' not in self.page.url:
                    self.page.goto('https://vip.ccpc360.com/#/dashboard', timeout=45000)
                self.page.bring_to_front()
                return {'status': 'waiting_for_user', 'message': '请在专用 Chrome 中完成登录；完成后调用 check_login。此操作不会搜索项目。'}
            if action in ('filters','details','search'):
                if self._verification_page is not None:
                    return {'status': 'verification_required', 'operation': 'project_detail',
                            'message': '上次详情查询需要人工验证，请调用 open_login 查看，处理后调用 check_login。'}
                state=self.session_status()
                if state['status']!='authenticated':return state
                if action=='filters':return {'status':'ok','kind':args[0],'options':self.options(*args)}
                if action=='details':return self.detail_native(*args)
                return self.search_native(args[0])
            return {'status': 'invalid_action'}
        except QueryFailure as exc:
            return exc.result
        except Exception as exc:
            if action == 'filters' and self.page is not None and not self.page.is_closed():
                try:
                    issue = self.notice_error(self.page, 'filter_options')
                    if issue:
                        return issue.result
                except Exception:
                    pass
            # Browser errors can contain request URLs or headers; do not return raw exceptions.
            return {'status': 'error', 'error_type': type(exc).__name__,
                    'message': '操作未完成，请检查网络、Chrome 安装及专用配置是否被其他进程占用。'}

    def close(self):
        try:
            if self.context:
                self.context.close()
        finally:
            if self.playwright:
                self.playwright.stop()
            self.context = self.page = self.playwright = None

service = BrowserService()

@asynccontextmanager
async def lifespan(app):
    try:
        yield {}
    finally:
        await service.call('close')
        service.pool.shutdown(wait=True)

mcp = FastMCP('ccpc-projects', lifespan=lifespan)

@mcp.tool()
async def check_login() -> dict[str, Any]:
    """检查本机保存的中项网登录状态；不搜索。会打开或复用专用 Chrome。"""
    return await service.call('check')

@mcp.tool()
async def open_login() -> dict[str, Any]:
    """打开专用 Chrome 让用户手动登录，立即返回；不输入密码、不解验证码、不搜索。"""
    return await service.call('login')

@mcp.tool()
async def search_projects(keyword: str = '', limit: int = 100, regions: list[str] | None = None,
    industries: list[str] | None = None, stages: list[str] | None = None,
    investment_bands: list[str] | None = None, topics: list[str] | None = None,
    key_projects: list[str] | None = None, start_date: str = '', end_date: str = '',
    start_page: int = 1, max_pages: int = 5, start_offset: int = 0, title_include: list[str] | None = None,
    title_exclude: list[str] | None = None, exclude_reference: bool = False) -> dict[str, Any]:
    """按本次地区、行业等网站原生条件自动翻页，返回精简候选。先语义筛选，再调用 get_project_details，不自动抓详情。"""
    if not (keyword.strip() or regions or industries):
        return {'status':'invalid_argument','message':'至少提供本次关键词、地区或行业之一。'}
    if not 1<=limit<=500 or not 1<=start_page<=10000 or not 1<=max_pages<=20 or not 0<=start_offset<50:
        return {'status':'invalid_argument','message':'limit 1–500，start_page 1–10000，max_pages 1–20。'}
    from datetime import date
    try:
        for d in (start_date,end_date):
            if d:date.fromisoformat(d)
        if start_date and end_date and start_date>end_date:raise ValueError()
    except ValueError:return {'status':'invalid_argument','message':'日期应为 YYYY-MM-DD，开始日期不得晚于结束日期。'}
    spec=dict(keyword=keyword.strip(),limit=limit,regions=regions or [],industries=industries or [],
              stages=stages or [],investment_bands=investment_bands or [],topics=topics or [],
              key_projects=key_projects or [],start_date=start_date,end_date=end_date,
              start_page=start_page,max_pages=max_pages,start_offset=start_offset,title_include=title_include or [],
              title_exclude=title_exclude or [],exclude_reference=exclude_reference)
    return await service.call('search',spec)

@mcp.tool()
async def get_filter_options(kind: str, query: str = '', limit: int = 100) -> dict[str, Any]:
    """查询网站原生筛选名称/代码/路径。kind: region, industry, stage, investment, topic, key_project。"""
    if kind not in ('region','industry','stage','investment','topic','key_project'):
        return {'status':'invalid_argument','message':'筛选类别无效。'}
    if not 1<=limit<=300:return {'status':'invalid_argument','message':'limit 应为 1–300。'}
    result=await service.call('filters',kind,query)
    if result['status']=='ok':
        result['total']=len(result['options']);result['options']=result['options'][:limit]
        result['truncated']=result['total']>limit
    return result

@mcp.tool()
async def get_project_details(project_ids: list[str], reveal_contacts: bool = False,
                              max_contact_views: int = 5) -> dict[str, Any]:
    """仅抓取本次搜索后选中 ID 的详情与联系人。reveal_contacts 才正常点击查看电话，可能消耗账号查看次数；不接受付费/确认弹窗。"""
    if not project_ids or len(project_ids)>10 or not 0<=max_contact_views<=20:
        return {'status':'invalid_argument','message':'每批 1–10 个项目，电话查看上限 0–20。'}
    return await service.call('details',list(dict.fromkeys(project_ids)),reveal_contacts,max_contact_views)

if __name__ == '__main__':
    mcp.run(transport='stdio')
