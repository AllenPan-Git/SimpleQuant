"""每页共用的外框：左侧栏（标志、栏目、语言、主题）"""

from contextlib import contextmanager

from nicegui import app, ui

from simplequant import telemetry
from simplequant.i18n import LANGS, tr
from gui import theme, update, paper_job, cloud_ui
from gui.common import t, lang, set_lang, dark, set_dark

# (路由, 文字键, 图标)：全部页面（注册路由、页面标题用）
PAGES = [
    ("/", "nav.home", "home"),
    ("/research", "nav.research", "auto_awesome"),
    ("/data", "nav.data", "storage"),
    ("/timing", "nav.timing", "show_chart"),
    ("/selection", "nav.selection", "filter_list"),
    ("/factors", "nav.factors", "science"),
    ("/paper", "nav.paper", "account_balance_wallet"),
    ("/allocation", "nav.allocation", "pie_chart"),
    ("/tools", "nav.tools", "build"),
    ("/settings", "nav.settings", "settings"),
]

_THEMES = [(None, "brightness_auto"), (False, "light_mode"), (True, "dark_mode")]

# 侧栏（界面重构计划 4.1）：(路由, 文字键, 图标, 分组, 也算本栏目的其他路由)
# 分组变化处画一条细线；"bottom" 组贴在侧栏底部
NAV = [
    ("/", "side.today", "today", "today", ()),
    ("/research", "side.research", "auto_awesome", "work", ()),
    ("/timing", "side.timing", "show_chart", "work", ()),
    ("/selection", "side.selection", "filter_list", "work", ()),
    ("/allocation", "side.allocation", "pie_chart", "work", ()),
    ("/factors", "side.factors", "science", "work", ()),
    ("/paper", "side.paper", "account_balance_wallet", "paper", ()),
    ("/data", "side.data", "storage", "data", ()),
    ("/tools", "side.tools", "build", "data", ()),
    ("/settings", "side.settings", "settings", "bottom", ()),
]


def _clean_path(path: str) -> str:
    """去掉 query 和 fragment，归一化为标准路由路径"""
    p = (path or "/").split("?", 1)[0].split("#", 1)[0].rstrip("/")
    return p or "/"


def navigate(path: str, refresh_same: bool = False, client=None):
    """跳转路由；单页模式下若目标与当前路径相同且 refresh_same=True，原地重画子页面"""
    if client is None:
        try:
            client = ui.context.client
        except RuntimeError:
            return
    if getattr(client, "_deleted", False):
        return
    sp = getattr(client, "_sq_sub_pages", None)
    if refresh_same and sp is not None:
        cur = _clean_path(client.sub_pages_router.current_path)
        if cur == _clean_path(path):
            sp.refresh()
            return
    with client.layout:
        ui.navigate.to(path)


def spa_shell(routes_map: dict):
    """单页外框：左侧栏、主题、模拟盘全局监听只建一次，右侧主内容区由 ui.sub_pages 无白闪局部替换"""
    client = ui.context.client
    client._sq_spa = True  # noqa: SLF001
    initial = _clean_path(client.sub_pages_router.current_path)
    dm = theme.apply(dark())
    paper_job.watch(paper_job.notify_done)      # 模拟盘更新在哪个页面结束，就在哪个页面弹结果
    # 侧栏界面的样式写在 body.sq-new 下（两套界面并存时留下的类名）；sq-side-open：窄窗口下侧栏保持展开
    ui.query("body").classes("sq-new" + (" sq-side-open" if side_open() else ""))
    sync_nav = _sidebar(initial, dm)
    sp = ui.sub_pages(routes_map, show_404=False).classes("w-full sq-sub-pages")
    client._sq_sub_pages = sp  # noqa: SLF001
    client.sub_pages_router.on_path_changed(lambda p: sync_nav(_clean_path(p)))


@contextmanager
def frame(route: str):
    """用法：with frame("/data"): ...页面内容..."""
    telemetry.set_ui_info(lang(), "new")
    telemetry.count(f"page:{route}")
    if route == "/factors":
        telemetry.milestone("factor_lab")
    if not getattr(ui.context.client, "_sq_spa", False):
        dm = theme.apply(dark())
        paper_job.watch(paper_job.notify_done)
        ui.query("body").classes("sq-new" + (" sq-side-open" if side_open() else ""))
        _sidebar(route, dm)

    with ui.column().classes("sq-main sq-page-view w-full max-w-[1200px] mx-auto px-8 pt-8 pb-24 gap-5"):
        update.banner(route)     # 新版本提示、上次更新的结果
        yield
        ui.label(t("gui.disclaimer")).classes("sq-page-foot").mark("page_disclaimer")


def _lang_switch():
    """中 · EN"""
    def on_lang(lg):
        if lg != lang():
            set_lang(lg)
            ui.navigate.reload()
    with ui.row().classes("items-center gap-1 no-wrap"):
        for i, lg in enumerate(LANGS):
            if i:
                ui.label("·").classes("sq-faint text-xs")
            ui.label({"zh": "中", "en": "EN"}.get(lg, lg)).classes("sq-top-link" + (" on" if lg == lang() else "")) \
                .on("click", lambda lg=lg: on_lang(lg))


def _theme_button(dm):
    """跟随系统 → 浅色 → 深色（原地切换 + CSS 平滑过渡，不整页刷新）"""
    state = {"idx": next(i for i, (v, _) in enumerate(_THEMES) if v == dark())}

    def cycle_theme():
        state["idx"] = (state["idx"] + 1) % len(_THEMES)
        val, icon = _THEMES[state["idx"]]
        set_dark(val)
        ui.run_javascript(
            "document.documentElement.classList.add('sq-theme-anim');"
            "clearTimeout(window._sqThemeT);"
            "window._sqThemeT=setTimeout(()=>document.documentElement.classList.remove('sq-theme-anim'),1350);"
        )
        dm.set_value(val)
        btn.props(f"icon={icon}")

    btn = ui.button(icon=_THEMES[state["idx"]][1], on_click=cycle_theme).props("flat round dense size=sm") \
        .classes("sq-muted").tooltip(t("gui.theme"))


def nav_section(route: str) -> str | None:
    """侧栏里 route 属于哪个栏目（文字键）；不在侧栏里时为 None"""
    return next((key for r, key, _, _, also in NAV if route == r or route in also), None)


def side_open() -> bool:
    """窄窗口下侧栏是否保持展开（用户点过「展开侧栏」）；宽窗口一直显示文字，不看这个设置"""
    return bool(app.storage.general.get("side_open"))


_PENDING_CACHE: tuple[str, float, float, int] | None = None


def _paper_pending() -> int:
    """侧栏「模拟盘」旁的数字：全部模拟账户的待执行交易合计；按目录与短 TTL 缓存，避免每次切页扫盘"""
    global _PENDING_CACHE
    try:
        import time
        from simplequant.paper import account as acc_mod, list_accounts
        from ui.shared import pending_trades
        root = acc_mod.PAPER_ROOT
        now = time.monotonic()
        mtime = root.stat().st_mtime if root.exists() else -1.0
        if (_PENDING_CACHE and _PENDING_CACHE[0] == str(root)
                and _PENDING_CACHE[1] == mtime and now - _PENDING_CACHE[2] < 3.0):
            return _PENDING_CACHE[3]
        n = pending_trades(list_accounts())
        _PENDING_CACHE = (str(root), mtime, now, n)
        return n
    except Exception:  # noqa: BLE001 - 侧栏只是提示，读坏了不影响页面
        return 0


def _sidebar(route: str, dm):
    """左侧栏。窗口窄于 theme.SIDE_MINI_BELOW 时折成图标列、悬停显示名称（纯 CSS，见 theme.py 的说明）；
    窄窗口下点底部的箭头可以展开回原宽度，记在 app.storage.general["side_open"]。
    返回 sync_nav(new_route) 供单页路由切换时原地更新当前栏目高亮。"""
    pending = _paper_pending()
    cur = nav_section(route)
    links: dict[str, tuple[ui.link, str]] = {}
    with ui.left_drawer(value=True, fixed=True, bordered=True).props(f"width={theme.SIDE_W} behavior=desktop") \
            .classes("sq-side column no-wrap").mark("sq_sidebar"):
        with ui.element("div").classes("sq-logo").on("click", lambda: ui.navigate.to("/")).mark("logo"):
            ui.html("<div class='sq-logo-full'>Simple<span>Quant</span></div><div class='sq-logo-mini'>S<span>Q</span></div>")
        ui.label(_masthead_date()).classes("sq-side-date").mark("side_date")
        nav = ui.element("nav").classes("sq-side-nav")
        nav.props["aria-label"] = t("side.nav")
        # 点击侧栏栏目时前端立即切换选中高亮，不必等后端建完新页面往返（真实路由结果仍由 sync_nav 兜底同步）
        nav.on("click", js_handler="""(e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
            const item = e.target.closest('a.sq-side-item');
            if (!item) return;
            e.currentTarget.querySelectorAll('a.sq-side-item.on').forEach(el => {
                if (el !== item) { el.classList.remove('on'); el.removeAttribute('aria-current'); }
            });
            item.classList.add('on');
            item.setAttribute('aria-current', 'page');
        }""")
        with nav:
            for i, (r, key, icon, group, _) in enumerate(NAV):
                if i and group != NAV[i - 1][3]:
                    if group == "bottom":
                        ui.element("div").classes("sq-side-space")
                        cloud_ui.sidebar_cloud_card()
                    else:   # 分组名；图标列下 CSS 把它变回一条细线
                        with ui.element("div").classes("sq-side-sep"):
                            ui.label(t(f"side.group_{group}")).classes("sq-side-group")
                links[key] = _side_item(r, t(key), icon, on=key == cur, n=pending if r == "/paper" else 0)
        with ui.element("div").classes("sq-side-foot"):
            _lang_switch()
            _theme_button(dm)
            _side_toggle()
        ui.label(t("side.disclaimer")).classes("sq-side-note").mark("side_disclaimer")

    def sync_nav(new_route: str):
        sec = nav_section(new_route)
        for key, link in links.items():
            if key == sec:
                link.classes(add="on")
                link.props["aria-current"] = "page"
            else:
                link.classes(remove="on")
                link.props.pop("aria-current", None)
            link.update()

    return sync_nav


def _masthead_date(today=None) -> str:
    """侧栏报头的日期：「2026年11月3日　星期二」/「Tuesday, Nov. 3, 2026」"""
    import datetime as dt
    d = today or dt.date.today()
    return t("side.date", y=d.year, m=d.month, d=d.day, w=t("side.weekdays").split(",")[d.weekday()],
             mon=t("side.months").split(",")[d.month - 1])


def _side_item(route: str, name: str, icon: str, on: bool, n: int = 0):
    """侧栏的一个栏目：真正的链接（键盘 Tab 能选中）；n > 0 时名称后面显示数字，图标列下变成小红点"""
    label = f"{name} · {t('side.pending', n=n)}" if n else name
    link = ui.link(target=route).classes(remove="nicegui-link") \
        .classes("sq-side-item" + (" on" if on else "")).mark(f"nav:{route}")
    link.props["aria-label"] = label
    if on:
        link.props["aria-current"] = "page"
    with link:
        ui.icon(icon, size="18px")
        ui.label(name).classes("sq-side-label")
        badge = ui.label(str(n)).classes("sq-side-badge").mark("nav_badge") if n else None
        if route == "/paper":       # 模拟盘更新中：数字换成百分比，底部一条细进度线
            paper_job.side_indicator(hide=badge)
        # 只在图标列下显示（宽窗口、窄窗口展开时由 CSS 隐藏）
        ui.tooltip(label).classes("sq-tip sq-side-tip").props('anchor="center right" self="center left" :offset="[8, 0]"')
    return link


def _side_toggle():
    """窄窗口下展开 / 收起侧栏（宽窗口不显示）。只改 body 的 class，不重画页面"""
    def flip():
        is_open = not side_open()
        app.storage.general["side_open"] = is_open
        if is_open:
            ui.query("body").classes(add="sq-side-open")
        else:
            ui.query("body").classes(remove="sq-side-open")
        btn.set_icon("chevron_left" if is_open else "chevron_right")
        tip.set_text(t("side.collapse" if is_open else "side.expand"))
    is_open = side_open()
    btn = ui.button(icon="chevron_left" if is_open else "chevron_right", on_click=flip) \
        .props("flat round dense size=sm").classes("sq-muted sq-side-toggle").mark("nav_collapse")
    with btn:
        tip = ui.tooltip(t("side.collapse" if is_open else "side.expand")).classes("sq-tip")


def page_title(route: str, subtitle: str | None = None, subtitle_full: str | None = None):
    """页面标题：朱红小字（所在栏目）+ 宋体大标题 + 可选说明

    给了 subtitle_full 时，说明只显示 subtitle 一行，点「详细说明」看全文（widgets.hint）"""
    key = next(k for pth, k, _ in PAGES if pth == route)
    title = t(key).split(". ", 1)[-1]
    # 眉标是所在栏目；栏目名和标题相同时（模拟盘、设置等）用英文大写，免得上下重复
    sec = nav_section(route)
    eyebrow = t(sec) if sec and t(sec) != title else tr(key, "en").split(". ", 1)[-1].upper()
    with ui.column().classes("gap-1 pb-1"):
        ui.label(eyebrow).classes("sq-eyebrow").mark("page_eyebrow")
        ui.label(title).classes("sq-title")
        if subtitle and subtitle_full:
            from gui.widgets import hint
            hint(subtitle, subtitle_full, classes="sq-subtitle", mark="page_hint")
        elif subtitle:
            ui.label(subtitle).classes("sq-subtitle")
