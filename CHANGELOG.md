# 更新记录 / Changelog

每个版本的更新内容。`tools/release.py` 发版时从这里取对应版本的两节，填进 GitHub 发布说明；
发版前把「未发布」改成版本号和日期。

Changes in each release. `tools/release.py` copies the matching section into the GitHub release notes.

## 4.1.0（2026-12-29）

### 更新内容
- 新增：自定义买卖规则支持为右侧指标设置自定义倍数（如 `2×均量`、`0.95×均线`），并新增持仓指标「持仓最高点回撤(ATR倍数)」（标准吊灯止损，避免与百分比/价格量纲混淆）；同步适配独立 Python 脚本、聚宽/掘金/QMT 导出及 AI 规则生成
- 改进：买入资金比例设为 100% 或遇次日高开、多标的同日下单导致开盘可用资金不足时，自动按实际开盘价与滑点佣金向下取整手成交，避免整笔买单因资金不足作废而踏空（同步适配独立 Python 脚本与选股回测）
- 修复：修复多因子选股与可转债页因残留无效或已删除因子导致表单渲染中断、点击回测报 `NameError` 的问题
- 修复：修复带时区行情在展示回测成交明细（`real_orders`）时因时区不匹配或索引重复导致的 `TypeError` 报错

### Changes
- Added: custom rule builder now supports custom multipliers on right-hand indicators (e.g. `2×Volume MA`, `0.95×SMA`) and adds the `dd_from_high_atr` position indicator ("Drawdown from high (×ATR)", Chandelier trailing stop); synchronized with standalone Python script, JoinQuant/MyQuant/QMT exports, and AI rule generation
- Improved: when buy capital ratio is set to 100% or a gap-up / multi-asset simultaneous buy exceeds available cash at the next open, buy orders now automatically scale down to the largest affordable whole lot instead of being rejected with `Order.Margin` (also applied to standalone scripts and stock selection backtests)
- Fixed: filtered stale or deleted factor keys before rendering the factor selector on stock-selection and convertible-bond pages, preventing `ValueError` during render and subsequent `NameError` when clicking Run backtest
- Fixed: normalized timezone-aware and duplicate timestamps in `real_orders()` when converting filled orders to real shares/prices, preventing `TypeError` in backtest report tables

## 4.0.1（2026-12-27）

### 更新内容
- 改进：定比再平衡策略支持仅选择 1 个标的，实现单标的与现金之间的定比再平衡（可配合资金设置中的闲置现金年化收益模拟货基利息）；同步适配独立 Python 脚本、聚宽/掘金/QMT 导出及调仓日相位检验
- 修复：修复本地行情「更新到最新」在任务被取消或关闭窗口时因异步返回值非列表导致的 `TypeError` 报错

### Changes
- Improved: fixed-weight rebalancing now supports selecting a single asset to rebalance between that asset and cash (configurable with idle cash yield in capital settings); updated standalone Python script, platform exports, and rebalance-phase checks accordingly
- Fixed: guarded against `None` returns when "Update to latest" is cancelled or the window closes, preventing a `TypeError`

## 4.0.0（2026-12-19）

### 更新内容
- 新增：首页与左侧栏新增「AI 研究（`/research`）」一句话全链路研究工作流，覆盖择时、多因子选股（含新建自定义因子静态检查、代码明文确认与防过长截断）及可转债，自动完成规划、本机数据核对、回测、可信度体检与 AI 研报评审，支持切页保留、记入首页「最近的报告」、一键保存策略及导出 `.md` 研究报告 / `.sqplan` 方案
- 新增：托管 AI 专属「深度迭代优化（V1 → V2 对照）」与云端精选研究专题热加载，基于 V1 策略与可信度体检由云端诊病处方库生成克制修订版并执行同口径对照回测，输出 V1 vs V2 核心指标对比表与客观研判结论（支持一键采纳 V2 或保留 V1）
- 新增：回测报告新增最大回撤持续时间（含截至期末未修复标注）与年度/月度周期收益拆分等扩展统计
- 改进：统一首页与 AI 研究页示例按钮为研报风细线小标签，并对齐 AI 研究与择时/选股/可转债工作台的默认资金费率、切片与预热口径

### Changes
- Added: new end-to-end "AI Research (`/research`)" workflow accessible from both Home and the sidebar, covering timing, multi-factor stock selection (with static checks and explicit confirmation before saving/running new custom factors), and convertible bonds; automates planning, local data readiness checks, backtesting, credibility audits, and AI review with cross-page session persistence, Recent reports integration, strategy saving, and `.md` / `.sqplan` export
- Added: hosted-only "Deep Iteration (V1 → V2 Comparison)" and live cloud research topics, generating disciplined V2 revisions from cloud diagnostics under identical data/cost settings with side-by-side metrics and candid adoption verdicts
- Added: max drawdown duration (with unrecovered-at-end flag) and period-breakdown return statistics in backtest reports
- Improved: unified example buttons to match the editorial hairline style, and aligned default broker, slicing, and warmup conventions between AI Research and the Timing/Selection workbenches

## 3.11.1（2026-12-03）

### 更新内容
- 修复：修复可转债模拟盘更新数据上报上交所转股比例（`cb_sse_conv`）进度步骤时因步骤键未注册导致报 `ValueError: list.index(x): x not in list` 更新失败的问题，并补齐对应界面进度文案与未知步骤键兜底

### Changes
- Fixed: registered the `cb_sse_conv` progress step for convertible-bond paper-account data updates (fixing `ValueError: list.index(x): x not in list`), added the matching UI progress label, and guarded against unknown progress step keys

## 3.11.0（2026-12-03）

### 更新内容
- 调整：下架软件内「云端离线数据包下载」入口与引导文案，保留本地 ZIP 数据包导出/导入及 AI 云端托管服务
- 新增：可转债数据支持按年拉取上交所转股比例以补齐沪深可转债历史剩余规模（`remain_size`）和换手率（`turnover`），开放 `turn20`（20 日平均换手率）因子用于可转债选股
- 改进：扩展中证 1000、创业板指、科创 50、中证 A500 等常见宽基 ETF / 指数的乐咕乐股 PE/PB 估值支持，BaoStock 宽基 ETF 日线与「更新到最新」自动补齐缺失的估值列
- 改进：择时、资产配置与模拟盘新建账户中的本地数据下拉列表按数字代码从小到大排序

### Changes
- Changed: removed the in-app cloud offline data pack download entry and prompts while keeping local ZIP export/import and AI cloud hosting
- Added: fetch annual SSE conversion ratios to populate historical remaining size (`remain_size`) and turnover (`turnover`) for convertible bonds, and enable the `turn20` (20-day average turnover) factor for convertible-bond selection
- Improved: expanded Legulegu P/E and P/B valuation support to CSI 1000, ChiNext, STAR 50, and CSI A500 broad-index ETFs/indices, and automatically backfill missing valuation columns in BaoStock broad-index ETF daily bars and "Update to latest"
- Improved: sorted local dataset dropdowns by numeric symbol in timing, allocation, and new paper-account forms

## 3.10.1（2026-12-02）

### 更新内容
- 改进：优化选股数据与可转债无数据时的引导提示与默认折叠布局，明确说明免费接口可直接下载及耗时预期，并将云端离线数据包作为可选加速方式
- 改进：按策略构建股票面板与更新模拟盘时仅按需加载所需的财务、分红与排雷数据，提升运行效率

### Changes
- Improved: clarified the empty-data guide and collapsed the data pack section by default on stock-selection and convertible-bond data pages so users clearly see free API download is available and cloud data packs are optional
- Improved: load only the required financials, dividends, and risk-check data when building stock panels for a specific strategy or updating paper-trading accounts

## 3.10.0（2026-12-01）

### 更新内容
- 新增：多因子选股与可转债资金分配支持「排名优先」模式与单只仓位上限设置——按排名依次各买一手，遇到资金不足或仓位限制时自动顺延下一名，再用剩余资金向等权目标补足，缓解小资金账户因高价标的凑不够一手导致的闲置资金问题
- 改进：择时规则策略在触发买入、卖出及按信号分批加仓时，运行日志与模拟盘「待执行信号」明确显示具体命中的买卖条件，便于复盘
- 修复：可转债条款随列表批量获取，避免模拟账户更新时因大量逐只请求触发东财访问暂停。可转债更新失败提示涵盖条款和日线
- 修复：补齐安装版新浪行情解码所需的 V8 运行文件，避免可转债日线下载失败。东方财富行情与数据中心分别暂停访问，避免行情接口连接失败时连带跳过可转债价值数据
- 修复：带时区的日线行情在绘制预览和回测图表时可能出现 JSON 序列化错误，导致图表无法显示

### Changes
- Added: rank-priority capital allocation and single-position cap settings for stock selection and convertible bonds — buys one lot per eligible candidate in rank order, skips candidates blocked by cash or cap limits, and allocates remaining cash toward equal-weight targets
- Improved: timing rule strategies now record the exact matched buy/sell conditions in execution logs and paper-trading pending signals for entries, exits, and signal-triggered scale-ins
- Convertible-bond terms are fetched with the bond list to avoid hundreds of individual requests during paper-account updates. Error messages now cover both terms and daily prices
- Fixed missing V8 runtime files for Sina Finance daily bars in packaged builds. Eastmoney quotes and Data Center requests now use separate cooldowns so quote failures do not skip convertible-bond valuation data
- Fixed a JSON serialization error that could prevent previews and backtest charts from displaying daily market data with timezone-aware timestamps

## 3.9.4（2026-11-30）

### 更新内容
- 修复：云端数据包下载新增 `Content-Length` 完整性校验、ZIP 文件头尾校验与自动断点续传（基于服务端 `Range / offset` 续传），并保留同版本断点缓存，解决大文件下载中途断流导致报 `BadZipFile: File is not a zip file` 的问题

### Changes
- Fixed: cloud data pack downloads now verify `Content-Length` completeness and ZIP integrity, automatically resume via server-side `Range / offset` on mid-stream disconnects, and preserve same-version partial downloads so truncated transfers no longer fail with `BadZipFile: File is not a zip file`

## 3.9.3（2026-11-30）

### 更新内容
- 修复：云端数据包下载、托管额度查询与模拟盘推送请求在校验 HTTPS 证书时，合并加载系统根证书与内置 `certifi` 根证书包，解决部分 Windows、macOS 或 Linux 环境下报 `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate` 导致无法下载云端数据包的问题

### Changes
- Fixed: cloud data pack downloads, hosted quota queries, and paper-trading notification requests now load both system root certificates and the bundled `certifi` CA store for HTTPS verification, resolving `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate` errors on affected Windows, macOS, and Linux environments

## 3.9.2（2026-11-30）

### 更新内容
- 修复：选股模拟盘「待执行信号」过滤掉单只配额或可用资金不足一手的 0 股买入信号，与实际开盘成交口径保持一致
- 修复：选股与可转债模拟盘更新数据时，若日线大面积下载失败将明确报错而不再静默推进；若基准指数领先于个股或个债日线，自动截断至最后有行情的交易日并提示「当天数据未发布」，避免调仓日被悄悄跳过
- 改进：可转债近期增量更新改用东方财富按日期批量分页拉取全市场价值分析数据（大幅减少请求次数），并为东方财富接口接入请求限速与熔断快速失败，降低触发限流的概率
- 修复：Windows 上界面状态文件被短暂占用时自动重试保存，避免最近的界面偏好和报告历史在重启后丢失
- 改进：设置页匿名反馈区补充说明，并在中文界面新增 B 站反馈置顶动态入口

### Changes
- Fixed: selection paper-trading pending signals now skip buy orders smaller than one lot (0 shares) and apply the same available-cash cap as actual open-price execution
- Fixed: selection and convertible-bond paper updates now surface errors when daily downloads fail broadly instead of advancing silently, and trim trailing days where the benchmark leads all constituent bars so rebalance dates are not skipped silently
- Improved: recent incremental convertible-bond updates now fetch Eastmoney valuation metrics in bulk by date instead of per-bond requests, with rate limiting and circuit-breaker fast-fail enabled for Eastmoney endpoints
- Fixed: Windows now retries saving interface state when the file is temporarily locked, preserving recent preferences and report history across restarts
- Improved: clarified anonymous feedback notice in Settings and added a Bilibili feedback thread link in the Chinese interface

## 3.9.1（2026-11-30）

### 更新内容
- 修复：增量补丁更新删除旧文件后自动清理对应 `__pycache__` 与变空的父目录，并在打包版启动时自动清理 `_internal` 下的残留空目录，彻底解决从 `v3.8.0` 及更早版本自动更新后因残留空目录（如 `simplejson`）被识别为命名空间包导致的启动报错
- 说明：若此前已自动更新至 `v3.9.0` 后无法打开，直接下载本版本完整安装包覆盖安装即可恢复（本地行情、策略、模拟账户与设置均会保留，不会丢失）

### Changes
- Fixed: incremental patch updates now remove stale `__pycache__` entries and prune emptied parent directories on Windows, macOS, and Linux, and packaged builds prune leftover empty directories under `_internal` on startup to prevent `ImportError` crashes (such as empty `simplejson` namespace packages) when upgrading from `v3.8.0` or earlier
- Note: if you already updated to `v3.9.0` and the app fails to start, download and run the full `v3.9.1` installer over the existing installation to recover (all local market data, strategies, paper accounts, and settings are preserved)

## 3.9.0（2026-11-29）

### 更新内容
- 新增：自动更新优先通过 Cloudflare R2 节点（`dl.simplequant.org`）下载更新清单与增量补丁，连接失败时自动回退至 GitHub Releases；官网与 README 同步提供直连高速下载入口
- 新增：工具页「持仓诊断」与「个股概览」支持本地行情库中的场内基金（ETF）日线，支持纯 ETF 或股基混合持仓的相关性与风险诊断
- 改进：重构「资产配置」页，移除风险测评问卷，改为直接设定风险档位（C1~C5）与最大回撤上限（%）进行规则权重试算与历史回测，并明确标注内置品种为历史回测示例标的
- 改进：全站左侧栏底部与各页面页脚新增统一的「仅供量化研究与历史回测，不构成投资建议」免责提示
- 改进：云端托管弹窗与数据包下载页输入含 AI 额度的组合卡码后自动记住托管凭证（纯数据包卡不覆盖自带体验额度），并修复弹窗跳转设置页与数据页的衔接

### Changes
- Added: auto-updates now prefer the Cloudflare R2 mirror (`dl.simplequant.org`) for manifests and incremental patches with automatic fallback to GitHub Releases; README and site now link to direct high-speed downloads
- Added: Tools ("Holdings checkup" and "Stock overview") now recognize local on-exchange fund / ETF daily datasets, supporting correlation and risk diagnostics for ETF-only or mixed portfolios
- Improved: redesigned the Asset Allocation page by removing the risk questionnaire in favor of direct risk-tier (C1–C5) and max-drawdown constraint controls for rule-based weight backtesting, clearly labeling built-in symbols as historical examples
- Improved: added a consistent research-only / non-investment-advice disclaimer in the sidebar and page footer across all pages
- Improved: entering a bundle voucher code with AI quota in the Cloud Hosted Services dialog or data-pack download automatically saves the hosted AI credential without overriding trial access for data-only vouchers, and fixed dialog navigation to Settings and Data Center

## 3.8.0（2026-11-27）

### 更新内容
- 新增：模拟盘「待执行信号」通知与推送——支持邮箱验证码绑定与研报风 HTML 邮件、Windows / macOS / Linux 原生桌面通知，以及 PushPlus、Server酱、企业微信、飞书、钉钉、Bark 与通用 Webhook 推送；支持多账户汇总与同日去重，仅由定时任务自动触发；Windows 定时任务启用开机补跑（`StartWhenAvailable`）
- 新增：首页「今日」新增「市场温度」轻指标栏，基于本机已有宽基估值与中债 10 年期国债收益率展示市盈率历史百分位、10 年期国债收益率与股债利差（ERP），并支持一键刷新本机数据源
- 新增：示例回测报告页增加「下一步」轻引导，便于一键切换标的重新回测或使用内置免费体验额度调用 AI 解读报告
- 改进：选股与可转债数据页在本地无数据时明确说明免费接口下载耗时、单日限额与断点续传机制，并补充云端离线数据包快速导入入口
- 改进：匿名使用统计调整为默认开启并透明告知（首次启动延迟 15 秒发送），首页提供明确告知条与「知道了 / 查看会发送什么 / 关闭统计」一键操作，并保留老用户此前的关闭选择

### Changes
- Added: Paper Trading "Pending signals" notifications — email verification with editorial-style HTML digests, native desktop notifications on Windows / macOS / Linux, plus PushPlus, ServerChan, WeCom, Feishu, DingTalk, Bark, and generic webhooks; aggregates across accounts with daily deduplication, triggered only by scheduled runs; Windows scheduled tasks now enable `StartWhenAvailable` catch-up runs
- Added: "Market temperature" strip on the Home page showing local broad-index P/E percentile, 10-year China government bond yield, and equity risk premium (ERP) from existing local data with one-click refresh
- Added: post-run next-step bar on the sample backtest report to quickly switch instruments and re-run or interpret the report with the built-in free AI trial
- Improved: empty-state guidance on Stock Selection and Convertible Bond data tabs explaining free-source download duration, daily request limits, resumable downloads, and the cloud offline data pack option
- Improved: anonymous usage statistics are now opt-out (enabled by default with a 15-second startup delay and a transparent Home notice offering "Got it", "See what is sent", and one-click "Disable"); existing users who previously opted out remain disabled

## 3.7.2（2026-11-27）

### 更新内容
- 改进：择时与多因子选股工作台顶部四步进度高亮随当前展开区、回测报告与验证标签实时同步；择时设置变更后自动隐藏不匹配的旧报告与验证结果并提示重新回测
- 改进：选股历史记录完整保存策略、股票池、区间、预热起点及资金费率，从首页打开时自动恢复设置并定位至回测标签，内存中已有该次报告时直接展示
- 改进：择时与选股回测报告支持直接进入模拟盘，自动展开新建模拟账户表单并预填策略、资金费率及标的或股票池；「从现在开始」新建择时模拟账户改为先保存再后台拉取首次行情，失败后可在原账户点击「重试初始化」
- 改进：优化回测报告排版与界面层级——核心指标置顶展示、风险提示移至图表前、次要指标与交易明细默认折叠；统一选股与可转债设置区折叠命名；模拟盘账户列表下方直接展示自动运行状态；验证入口与行情下载区补充用途及复权说明，模拟盘「待执行信号」明确标注计划执行开盘日与数据截至收盘日
- 改进：云端托管对话框新增选股与可转债离线数据包直达入口；数据页云端数据包输入框自动预填已保存的托管额度码，下载前自动核对云端版本以避免同版本重复下载

### Changes
- Improved: the 4-step progress indicator on Timing and Multi-Factor Selection workbenches now tracks the active section, report, or verification tab; changing timing settings automatically hides stale reports and verification results and prompts to re-run
- Improved: selection history records now save full run settings (strategy, universe, date range, warmup start, and capital/fees) and restore them when opened from Home, displaying cached reports directly when still in memory
- Improved: timing and selection backtest reports can jump directly into Paper Trading with the new-account form expanded and pre-filled; "Start from now" timing paper accounts now save first and fetch initial market data in the background, supporting in-place "Retry initialization" on failure
- Improved: refined report density and UI clarity — key metrics lead the summary row, risk warnings appear before charts, secondary metrics and trade logs collapse by default, setup collapsible labels are unified, paper trading displays scheduled-run status under the account list, verification/data views include concise guidance, and "Pending signals" clearly labels planned execution open date and data close date
- Improved: added quick links to stock and convertible-bond cloud data packs inside the Cloud Hosted Services dialog; data pack inputs auto-fill saved hosted voucher codes and check remote versions before downloading to avoid redundant re-downloads

## 3.7.1（2026-11-25）

### 更新内容
- 修复：在「数据」或「资产配置」页下载期间切换页面时，后台下载可继续，且不会尝试更新已关闭页面的进度界面
- 改进：重构为单页应用路由架构（`ui.sub_pages`），左侧导航栏、主题状态与连接常驻不重建，侧栏点击即时高亮，页面切换零白闪并加入合成层平滑入场动效
- 改进：大幅优化「数据」页与「资产配置」页切页流畅度——数据中心按标签页懒加载、本地库预览折叠区按需读取 Parquet 绘图、统计信息按目录时间戳缓存且排雷请求数改为后台异步估算；资产配置页折叠区按需挂载控件、合并本地库元数据扫描，并缓存组合结果图表分帧挂载
- 改进：深浅色主题切换过渡时间延长至 1200ms，全界面元素与 Plotly 图表文字、网格线协同柔和渐变，减轻明暗切换时的视觉刺激
- 改进：多因子选股与择时回测设置区右侧操作按钮组统一为展开时紧凑竖排、收起时横排布局，为左侧设置表单释放更多横向阅读空间

### Changes
- Fixed: downloads in Data Center and Asset Allocation can continue after navigating away without updating progress controls that have been removed
- Improved: migrated page navigation to a single-page application shell (`ui.sub_pages`) keeping the sidebar, theme, and connection persistent with instant sidebar highlight feedback, flash-free transitions, and smooth GPU-composited entrance animations
- Improved: significantly reduced page-switch latency on Data Center and Asset Allocation — lazy-rendered inactive data tabs and collapsed preview charts, cached dataset statistics by directory mtime with background risk-request estimation, deferred collapsed form controls and deduplicated dataset scans in Asset Allocation, and cached portfolio result charts across route switches
- Improved: extended light/dark theme transition duration to 1200ms across all UI surfaces, borders, and Plotly chart labels/gridlines for a gentler visual transition
- Improved: unified the right-hand action buttons in the multi-factor selection and timing setup bars into a compact vertical stack when expanded (horizontal when collapsed), freeing horizontal space for the setup form

## 3.7.0（2026-11-24）

### 更新内容
- 新增：多因子选股过滤条件支持「行业范围筛选」（排除或仅限指定证监会行业）、「金融行业豁免资产负债率与流动比率限制」，以及通用「因子区间筛选」（股票与可转债均支持任选内置因子或自定义因子，按原始数值上下限或当日截面百分位区间做初筛，股票池百分位可选全池或同行业内），同步兼容 `.sqplan` 方案文件、独立 Python 脚本导出、模拟盘与 AI 选股
- 新增：AI 辅助研究场景扩展——支持「持仓诊断 AI 体检报告」、「资产配置 AI 方案解读」、择时与选股结果页「可信度与样本外综合 AI 评审」、最近两次回测「A/B 对比 AI 解读」，以及策略自然语言增量修改与「按诊断生成改进版」迭代闭环
- 改进：侧栏与首页新增「云端托管服务」统一入口对话框，支持随时查询余量、就地填写托管额度码，并在免费体验额度用尽时提供就地引导

### Changes
- Added: multi-factor selection filters now support industry inclusion/exclusion (CSRC sectors), exempting financial-sector stocks from debt-ratio and current-ratio limits, and generic factor range/percentile pre-screens on any built-in or custom factor (both stock and convertible-bond pools; stock percentiles support pool-wide or within-industry ranking), integrated across `.sqplan` plans, standalone Python exports, paper trading, and AI strategy generation
- Added: expanded AI research workflows including portfolio holdings checkup reports, asset allocation commentary, holistic credibility & out-of-sample reviews on timing and selection reports, side-by-side A/B backtest comparison commentary, incremental natural-language strategy editing, and one-click iterative strategy refinement from AI diagnostics
- Improved: unified "Cloud Hosted Services" dialog in the sidebar and home page to check remaining quota, save voucher codes in place, and guide users smoothly when trial quota runs out

## 3.6.0（2026-11-23）

### 更新内容
- 新增：「SimpleQuant 托管接口（免配置）」成为默认 AI 预设：新设备无需申请或配置 API Key 即可直接体验 5 次 AI 功能；填入托管额度码（`sq-...`）后可继续使用，支持设置页随时查询余量与 0 消耗连接测试；亦可随时切换为自有 API Key，各服务商的密钥会自动分别保存，切换模型无需重输
- 新增：数据页「选股数据」与「可转债」均支持「云端数据包下载」，凭数据包下载码直接拉取并自动导入全量历史数据包；同步补齐可转债数据包导入支持
- 改进：深浅色主题切换改为原地平滑过渡（不再整页刷新），修复数据包上传组件在深浅色主题下的配色对比度，并优化选股数据页统计加载速度

### Changes
- Added: "SimpleQuant Hosted (no setup)" is now the default AI preset, giving each new device 5 free trial calls with no API key required; enter a hosted voucher code (`sq-...`) to continue, check remaining quota or test connectivity without consuming quota in Settings, or switch to your own API key at any time (API keys are remembered per preset)
- Added: "Cloud data pack download" in both the stock selection and convertible bond Data tabs to download and import prebuilt historical data packs with a voucher code, along with local zip import support for convertible bond data
- Improved: smooth in-place light/dark theme transitions without full page reloads, fixed uploader contrast in both themes, and sped up stock data tab statistics loading

## 3.5.1（2026-11-23）

### 更新内容
- 修复：在「因子实验室 → 因子研究」分析过自定义因子后，若在「自定义因子」中删除该因子，页面重绘报错的问题；已删除因子在旧回测结果中引用时亦会正常显示名称而不再报错
- 修复：在「设置」页测试大模型连接期间点击「保存」或离开设置页时，测试返回后后台报错的问题

### Changes
- Fixed: deleting a custom factor after analyzing it in Factor Lab → Factor Research raised an error when the page refreshed; deleted factors still referenced in previous backtest results now display a fallback label instead of raising an error
- Fixed: clicking Save or leaving the Settings page while an LLM connection test was still running caused a background error when the test returned

## 3.5.0（2026-11-21）

### 更新内容
- 改进：首次使用时，首页提供「用示例数据完成第一次回测」：下载沪深300ETF（510300）2015 年以来的日线，用双均线交叉策略回测后直接打开报告，无需先去数据页。下载其他标的可点下方链接前往「数据」页
- 改进：「选择数据保存位置」的询问由首次打开软件时改为首次打开「数据」页时，第一次打开软件不再先弹出对话框。数据保存位置仍可随时在「设置 → 数据保存位置」更改
- 修复：新安装的用户下载数据后，首页误显示面向老用户的「经典界面已移除」提示
- 修复：选股数据先按较晚的起始日下载、之后把起始日往前改时，已下载过的股票只补到最新，更早的那段一直缺失（例如先从 2021 年下载全 A，再改从 2019 年下载，2019～2020 年大部分股票没有数据）。日线、财务、分红、排雷数据均受影响。升级后在「数据 → 选股数据」把「开始日期」设为想要的日期，再点一次「下载 / 更新数据」即可补齐，无需删除已有数据
- 修复：下载过分红数据后导出的选股数据包，在另一台电脑导入时提示「数据包中有不认识的文件」

### Changes
- Improved: on first use, the home page offers "Run a first backtest on sample data": it downloads daily bars of the CSI 300 ETF (510300) since 2015, backtests an SMA crossover strategy and opens the report, with no need to visit the Data page first. A link below leads to the Data page for other instruments
- Improved: the "Choose where to keep data" prompt now appears the first time the Data page is opened instead of when the app first starts, so a first launch no longer opens with a dialog. The location can still be changed at any time under Settings → Data location
- Fixed: new installs saw the "classic interface removed" notice, meant for existing users, on the home page after downloading data
- Fixed: after downloading selection data from a later start date and then moving the start date earlier, stocks already downloaded were only updated to the latest day and the earlier period stayed missing (e.g. downloading all A-shares from 2021 and then from 2019 left most stocks without 2019–2020 data). Daily bars, financials, dividends and risk-screen data were all affected. After upgrading, set "Start date" under Data → Selection data and click "Download / update data" again to fill the gap; existing data does not need to be deleted
- Fixed: a selection data pack exported after downloading dividend data could not be imported on another computer ("unexpected file in data pack")

## 3.4.0（2026-11-20）

### 更新内容
- 改进：匿名使用统计改为在软件运行期间及时发送：统计数字有变化时最多每 10 分钟发送一次，首次完成下载数据、回测等步骤时立即发送，关闭软件时再发送一次（最多等待 3 秒）。此前每天最多发送一次，当天其后的使用情况须待下次打开软件方可发送。发送内容不变，仍可在「设置 → 使用统计与反馈」中查看或关闭
- 修复：3.3.0 打开数据页后，后台补中文简称期间（首次约 40 秒）若下载或更新了同一标的，被替换的旧数据可能仍留在本地数据库列表中，选用时回测报错「找不到文件」。现已修复；已出现的此类残留条目升级后将不再显示，无需手动处理
- 修复：下载行情或更新利率数据期间离开数据页，任务完成后后台报错的问题。数据本身此前已正常保存，不受影响

### Changes
- Improved: anonymous usage statistics are now sent while the app is running: at most once every 10 minutes when they change, right away the first time a step such as data download or a backtest is completed, and once more when the app closes (waiting at most 3 seconds). Previously they were sent at most once a day, so the rest of a day's usage waited until the app was next opened. The content is unchanged and can still be viewed or turned off under Settings → Usage statistics & feedback
- Fixed: in 3.3.0, downloading or updating a symbol while the Data page was still filling in short names in the background (about 40 seconds the first time) could leave the replaced dataset in the local database list, and backtests using it failed with "file not found". Fixed; any such leftover entries disappear after upgrading
- Fixed: leaving the Data page while a download or interest-rate update was running caused a background error when it finished. The data itself was already saved correctly

## 3.3.0（2026-11-18）

### 更新内容
- 新功能：本地数据库新增「全部更新到最新」，预览区亦可单独更新所选数据。在线下载的数据将按其原有的来源、复权方式与品种，自最后一个交易日补齐至最近一个收盘日，并保存为同一份数据；回测页此前选定的数据将自动改用更新后的版本。若最后一个交易日的新旧价格不一致（通常因前复权期间发生分红），该数据不予更新，并提示重新下载完整区间。CSV 导入与通达信本地数据不在更新范围内；模拟盘更新期间暂不可用。此外，模拟盘每日定时更新及手动更新完成后，将同时把本地数据库更新至最新，结果记入模拟盘运行日志；如不需要，可在设置页关闭。本功能源自 B 站观众的建议
- 改进：本地数据库里手动输入代码下载的数据，名称不再只有代码，自动补上中文简称（如「601318 中国平安」）；之前下载的也会补上。简称来自 BaoStock 的证券列表（股票、ETF、指数、可转债），第一次打开数据页时在后台下载，约 40 秒，之后存在本地。同一代码既是指数又是股票时（如 000001），按下载时选的品种区分。来自 B 站观众的建议

### Changes
- New: "Update all to latest" in the local database, plus a per-dataset update in the preview. Each online dataset is extended from its last day to the latest close using its own source, adjustment and asset type, and kept as one dataset; the backtest page switches from the old one automatically. If prices on the last day do not match (usually a dividend under forward adjustment), it is left unchanged with a note to re-download the whole period. CSV and local TDX data are skipped; unavailable while paper trading is updating. Paper trading's daily scheduled update and manual updates now also bring the local database up to date afterwards, with results in the paper-trading log; this can be turned off in Settings. Suggested by a Bilibili viewer
- Improved: data downloaded by typing a code into the local database now gets its Chinese short name (e.g. "601318 中国平安") instead of the bare code; earlier downloads are named too. Names come from BaoStock's securities list (stocks, ETFs, indices, convertible bonds), downloaded in the background the first time you open the Data page (about 40 seconds) and then kept locally. Where one code is both an index and a stock (e.g. 000001), the asset type chosen at download decides

## 3.2.3（2026-11-15）

### 更新内容
- 改进：中证指数官网的历史行情未及时更新时，可转债数据不再跟着停住。可转债的交易日历与基准取自中证转债指数，官网缺最近几天时（如 2026-11-12、11-13），即使各只转债的行情已下载，回测与模拟账户也只到指数的最后一天，模拟盘提示「当天数据尚未发布」。现在指数缺最近几天或官网无法连接时，依次改用东方财富、腾讯的同一指数补齐；补之前核对两边最近几个重合交易日的开盘与收盘，不一致则不补。当天 18 点前不取当天的数据

### Changes
- Improved: convertible-bond data no longer stalls when the CSI website is late publishing index history. The trading calendar and benchmark for convertible bonds come from the CSI Convertible Bond Index, so when the website lacked the latest days (e.g. 12 and 13 Nov 2026), backtests and paper accounts stopped at the index's last day even though the bonds' own bars had been downloaded, and paper trading reported "data not published yet". When the index lacks recent days or the website cannot be reached, the same index is now taken from Eastmoney, then Tencent; open and close on the most recent overlapping days are compared first, and nothing is added if they disagree. Today's bar is not taken before 18:00

## 3.2.2（2026-11-10）

### 更新内容
- 修复：更改数据保存位置并「立即重启」后，这一次运行里界面偏好（语言、深浅色、侧栏展开）与首页「最近的报告」保存不下来，后台反复报错；再次启动后恢复正常。原因是重启后的程序仍向原位置保存，而原位置随后已被删除（3.2.0 引入）
- 修复：数据中心「选股数据」「可转债」下载途中切换到其他页面，之后下载失败或有个别条目出错时后台报错（下载本身不受影响，已下载的数据都已保存）。工具页的个股概览、持仓诊断与多因子选股、因子实验室的面板载入同样处理
- 改进：匿名使用统计里的出错位置更具体，只有模块名、函数名与代码行号，不含错误消息、文件路径和数据。出错处是多处共用的界面构件时，加上调用它的那一层；出错处不在本软件代码里时，记所在的第三方库函数（之前一律记为 unknown）

### Changes
- Fixed: after changing the data location and choosing "Restart now", interface preferences (language, light/dark, sidebar) and "Recent reports" on the home page were not saved during that run, with repeated background errors; the next launch was normal again. The restarted app kept saving to the old location, which had been deleted by then (introduced in 3.2.0)
- Fixed: a background error when a "Stock data" or "Convertible bonds" download in the Data center failed, or finished with some items in error, after you had moved to another page (the download itself was not affected; everything downloaded was saved). Stock overview and holdings check on the Tools page, and panel loading in stock selection and the factor lab, are handled the same way
- Improved: error locations in the anonymous usage statistics are more specific: module name, function name and source line number only, with no error messages, file paths or data. When the error is in an interface component shared by many pages, the caller is added; when it is outside this app's code, the third-party library function is recorded (previously always "unknown")

## 3.2.1（2026-11-10）

### 更新内容
- 改进：同一标的分段下载的行情自动合并为一份（感谢用户反馈）。数据页下载时，本地已有同一数据源、代码、周期、复权的数据，且区间与这次有重叠，重叠的日子价格一致时，拼成一份完整数据（重叠处以新下载的为准），旧的几份删除，回测页等处记住的旧数据自动改用合并后的。重叠日价格对不上时（如前复权中间发生过分红、加法与等比复权混用）不合并，并提示下载整个区间；两段首尾相接但没有重叠的日子时无法核对，提示让区间多重叠几天。之前每次下载各存一份，例如先下 2015～2020、再下 2020～2025，数据库里是两份，回测只能选其一。数据库里已有的分段数据（升级前下载的）可点本地数据库上方的「合并分段数据」一次合并，结果逐条列出；没有可合并的数据时不显示该按钮

### Changes
- Improved: market data for the same symbol downloaded in pieces is now merged into one dataset (thanks to user feedback). When a download on the Data page overlaps existing data with the same source, symbol, frequency and adjustment, and prices agree on the overlapping days, the pieces are joined into one complete dataset (the new download wins where they overlap); the old pieces are deleted and pages that had them selected switch to the merged one. If prices disagree on the overlapping days (e.g. forward-adjusted data with a dividend in between, or additive mixed with proportional adjustment), nothing is merged and you are asked to download the whole period; pieces that adjoin without overlapping days cannot be checked, and you are asked to let the periods overlap by a few days. Previously each download was stored separately, so downloading 2015–2020 and then 2020–2025 left two datasets, and a backtest could use only one. Pieces already in the library (downloaded before this update) can be merged at once with "Merge split data" above the local library, which lists each result; the button appears only when there is something to merge

## 3.2.0（2026-11-09）

### 更新内容
- 新增：择时规则的两个持仓条件。「持仓最高点回撤（%）」为当前收盘价比建仓以来最高收盘价低了多少，用于移动止盈 / 跟踪止损（如「> 10」）；「持仓天数」为建仓以来的 K 线根数（成交当天算第 1 天，加仓不重新计），可用于超时平仓（如「>= 20」），或与其他卖出条件「全部满足」组合为最短持有期。导出的 Python 脚本与聚宽 / 掘金 / QMT 策略逐笔一致；AI 写策略可识别「移动止盈」「持有 N 天后卖出」等说法
- 新增：「资金与交易成本」中的「闲置现金年化（%）」，默认 0。择时、多因子选股与模拟账户中未买入证券的现金按此收益率计息（按自然日复利，每个交易日开盘前计入），相当于空仓时放在货币基金或国债逆回购里；利息计入收益、不计入投入，结果页显示累计利息。估值定投的储备仍按模板自身的收益率计息，不重复计算。导出的 Python 脚本同样计息；导出到聚宽 / 掘金 / QMT 时不计（以平台账户为准）
- 新增：模拟盘更新进度条。显示第几个账户、当前步骤（如「下载日线 · 120 / 332」）、百分比与用时，运行日志收进折叠区；更新期间切换到其他页面不会中断也不会丢失进度，侧栏「模拟盘」旁显示百分比和一条细进度线，回到模拟盘页仍可看到进度，更新结束时在当前页面提示结果；更新期间「更新」按钮变灰，避免重复启动
- 新增：可更改数据保存位置（感谢用户反馈）。设置页新增「数据保存位置」，显示所在磁盘、占用与可用空间；「更改位置…」将全部数据（行情、选股数据、模拟账户、策略、AI 设置）复制到新文件夹并核对，重启后生效，新位置启动成功后自动删除原位置的数据。选择的文件夹中已有 SimpleQuant 数据时（如重装系统后）可直接改用。数据位于 Windows 系统盘时，首次打开（含升级后的老用户）提示一次。移动硬盘未连接等导致新位置打不开时，本次使用默认位置并在首页提示
- 改进：数据下载等处的进度条统一为朱红（之前被默认样式盖成墨色）
- 移除：经典界面（顶部流程切换与步骤条，策略、回测、参数优化各占一页），设置页的「界面」选项一并去掉。3.x 中仍在使用经典界面的用户升级后自动换到侧栏界面，首页提示一次；策略、数据与模拟账户不受影响。旧的策略、回测、参数优化页地址会转到「择时策略」工作台

### Changes
- New: two position conditions for timing rules. "Drawdown from position high (%)" is how far the close is below the highest close since entry, for trailing stops (e.g. "> 10"); "Days held" counts bars since entry (the fill day is day 1; adding to the position does not reset it), for a time-based exit (e.g. ">= 20") or, combined with other sell conditions under "all", a minimum holding period. Exported Python scripts and JoinQuant / MyQuant / QMT strategies match trade for trade, and AI strategy writing understands phrases such as "trailing stop" and "sell after N days"
- New: "Idle cash yield (%/yr)" under Capital & trading costs, 0 by default. In timing, multi-factor selection and paper accounts, cash not invested in securities earns this yield (compounded by calendar day and credited before each open), as if parked in a money-market fund or reverse repo. Interest counts as return, not as invested capital, and the results show the total. The value-DCA reserve keeps its own rate and is not counted twice. Exported Python scripts accrue it too; exports to JoinQuant / MyQuant / QMT do not (the platform account decides)
- New: a progress bar for paper-account updates, showing the current account, step (e.g. "Downloading daily bars · 120 / 332"), percentage and elapsed time, with the run log in a collapsible section. Switching pages during an update no longer loses the progress: the sidebar shows a percentage and a thin progress line next to Paper trading, the paper trading page still shows the progress when you return, and the result is announced on whichever page is open when the update finishes. The update buttons are disabled while an update is running to avoid starting it twice
- New: the data location can be changed (thanks to user feedback). Settings has a new "Data location" section showing the drive, space used and free space; "Change location…" copies all data (market data, stock data, paper accounts, strategies, AI settings) to a new folder and verifies it. The change takes effect after a restart, and once the program starts from the new location the old copy is deleted automatically. A folder that already contains SimpleQuant data (e.g. after reinstalling the system) can be used directly. When data is on the Windows system drive, a one-time prompt appears on first launch (including for existing users after upgrading). If the new location cannot be opened (e.g. an external drive is not connected), the default location is used for that session with a note on the home page
- Improved: progress bars for data downloads and elsewhere are now vermilion, as intended (the default style had turned them ink-black)
- Removed: the classic interface (workflow switcher and step bar at the top, with separate Strategy, Backtest and Optimize pages), along with the Interface option in Settings. Anyone still using it in 3.x is moved to the sidebar interface on upgrade, with a one-time note on the home page; strategies, data and paper accounts are unaffected. The old Strategy, Backtest and Optimize page addresses now open the Timing workbench

## 3.1.0（2026-11-06）

### 更新内容
- 新增：匿名使用统计。第一次打开时首页询问一次（默认勾选，点「确定」后生效），可随时在「设置 → 使用统计与反馈」中关闭，「查看会发送什么」显示将要发送的原文。只发送随机安装编号、版本、系统、界面语言与界面版本、各步骤首次使用距安装的天数、按天汇总的使用次数与报错类型；不发送策略、股票代码、资金、回测结果、文件路径与 API Key。每天最多发送一次，详见 README「隐私与使用统计」
- 新增：「设置」中的反馈框，匿名提交意见，无需 GitHub 账号；附带版本与系统，不收集联系方式
- 修复：英文界面首页右上角数量为 1 时仍用复数（如「1 strategies」）

### Changes
- New: anonymous usage statistics. The home page asks once on first launch (checked by default; takes effect after clicking OK); it can be turned off at any time under Settings → Usage statistics & feedback, where "See what is sent" shows the exact content. Only a random install ID, version, system, interface language and version, days to first use of each step, and daily usage counts and error types are sent; strategies, stock codes, capital, backtest results, file paths and API keys are never sent. At most once a day; see "Privacy and usage statistics" in the README
- New: a feedback box in Settings for sending comments anonymously without a GitHub account; it includes the version and system and collects no contact details
- Fixed: the top-right of the English home page used the plural for a count of one (e.g. "1 strategies")

## 3.0.0（2026-11-05）

### 更新内容
- 改进：默认使用新版界面（左侧导航；择时策略、多因子选股各自的设置、回测与验证集中在一页；因子实验室；数据中心）。尚未选择过界面的用户升级后自动切换到新版，首页提示一次如何切回；在 2.x 中已明确选择「经典」的用户保持经典界面。经典界面仍可在「设置 → 界面」中选择，不再增加新功能，将在以后的版本中移除
- 改进（新版界面）：数据中心的「行情」标签不再分为三个子标签，自上而下依次为本地数据库（标题旁显示数据集个数；预览图表、下载 CSV、删除收进表格下方的折叠区）、在线下载、导入 CSV（折叠）
- 修复（新版界面）：择时工作台回测报告右侧「下一步」沿用了经典界面的步骤编号（「04 参数优化」「05 放入模拟盘」），改为与顶部四步进度一致的「03 验证」「04 放入模拟盘」
- 改进（新版界面）：择时工作台中规则用到利率而尚无利率数据时，提示文字改为「本地尚无中债利率数据」，不再提示前往「数据」页（旁边即有更新按钮）

### Changes
- Improved: the new interface is now the default (sidebar navigation; settings, backtest and validation of a timing or selection strategy on one page; the Factor lab; the data center). Users who never chose an interface switch to the new one after upgrading, and the home page explains once how to switch back; users who explicitly chose "Classic" in 2.x keep it. The classic interface can still be chosen under Settings → Interface; it gets no new features and will be removed in a later release
- Improved (new interface): the Market data tab of the data center no longer has three sub-tabs. It now shows, from top to bottom, the local library (with the number of datasets next to the heading; the preview chart, CSV download and delete are in a collapsible section below the table), Download, and Import CSV (collapsed)
- Fixed (new interface): the "Next steps" beside the Timing workbench's backtest report used the classic interface's step numbers ("04 Optimize parameters", "05 Paper trade it"); they now match the four-step progress at the top ("03 Validation", "04 Paper trade it")
- Improved (new interface): in the Timing workbench, when a rule uses interest rates but there is no rate data yet, the notice now says that ChinaBond rate data is missing instead of pointing to the Data page (the update button is right next to it)

## 2.7.0（2026-11-04）

### 更新内容
- 新增（新版界面）：「因子实验室」，侧栏「研究」组新增此栏目。因子研究、自定义因子、AI 因子挖掘集中在这一页，股票池与区间、已整理好的数据与「多因子选股」页共用，两页之间切换不会重新整理数据，研究结果也保留；保存的自定义因子可在选股回测中直接选用。股票池尚无数据时，可从提示处前往下载选股数据
- 改进（新版界面）：「多因子选股」页只保留「选股回测」「验证」两个标签（因子研究、自定义因子、AI 因子挖掘移至因子实验室，选股数据移至数据中心），顶部显示该选股策略的四步进度（设置 → 回测 → 验证 → 模拟盘），点击可前往对应位置。「验证」标签与择时工作台相同：左侧列出可信度检查、调仓日检验、滚动优化及各自的完成情况，右侧显示选中的一项；原「滚动优化」标签移入其中。经典界面不变
- 新增（新版界面）：选股设置中每个因子旁新增「去因子实验室检验」，点击打开因子实验室的因子研究并选好该因子；因子研究中新增「用这个因子回测」，将因子加入选股回测的因子列表（已有的不重复加入；已分析过时按 IC 的正负设定方向）并返回选股回测
- 改进（新版界面）：「数据」页改为数据中心，按数据类型分为「行情」（在线下载、导入 CSV、本地数据库）、「选股数据」（可选择股票池，不影响选股页当前的股票池）、「可转债」「利率」四个标签。选股数据不再在「多因子选股」页下载，选股页与因子实验室在股票池尚无数据时提供「前往下载选股数据」按钮，直接打开对应标签并选好该股票池
- 新增（新版界面）：缺少数据时就地下载。选股回测与因子实验室用到的因子或条件缺少财务、分红或排雷数据时，提示处直接提供「下载」按钮，只补下载缺少的这一类并在原地显示进度（排雷数据同时给出按每日额度约需几天的估计），完成后自动重新整理数据；择时工作台在本地尚无行情数据时可直接下载沪深300ETF（510300）日线作为示例，规则用到利率或利差条件而尚无利率数据时可直接更新。下载在后台进行，离开页面后回来仍显示进度；因 BaoStock 只能单连接，同一时间只进行一项下载
- 新增（新版界面）：择时工作台与「多因子选股」页的回测报告顶部显示「与上次相比」：列出与本次启动后上一次运行相比策略改了什么（如「超卖线（低于则买入） 30 → 25」「选股：持有前 10 只 → 持有前 20 只」，未改动时写「策略未改动」）、数据、区间、资金与费率的变化，以及年化收益率、最大回撤的前后数值与差（以「个百分点」表示）；点击「最近 5 次运行」可查看本次启动后最近 5 次运行的指标与每次的改动。记录只保存在本次启动期间，关闭程序后清空
- 修复（新版界面）：择时工作台与「多因子选股」页顶部的四步进度中，第一格的文字紧贴左边，与其余三格不一致
- 改进：深色模式下的文字颜色调暗，卡片、对话框、菜单、输入框与列表中的文字不再显示为纯白，图表文字同步调整，长时间阅读不再刺眼
- 改进：数据页（在线下载的 AKShare 说明、利率与信用利差）、策略编辑器（代码模式、分批加仓、AI 生成的条件类型）、模拟盘页、资产配置页的长段说明收成一行，点击「详细说明」可展开全文，再点「收起」恢复

### Changes
- New (new interface): the Factor lab, a new item in the Research group of the sidebar. Factor research, custom factors and AI factor mining are gathered on this page; the universe, date range and prepared data are shared with the Stock selection page, so switching between the two does not prepare the data again and research results are kept. Saved custom factors can be used directly in selection backtests. If the universe has no data yet, a button next to the notice leads to the download
- Improved (new interface): the Stock selection page now keeps only the Backtest and Validation tabs (factor research, custom factors and AI factor mining moved to the Factor lab, and selection data to the data center), and shows the selection strategy's four-step progress (Setup → Backtest → Validation → Paper trading) at the top; each step can be clicked to go there. The Validation tab works like the one in the Timing workbench: the credibility assessment, rebalance-day test and walk-forward optimization are listed with their status on the left, and the selected one is shown on the right; the former Walk-forward tab is now part of it. The classic interface is unchanged
- New (new interface): each factor in the selection settings has a "Test in the Factor lab" button that opens factor research in the Factor lab with that factor selected, and factor research has "Backtest with this factor", which adds the factor to the selection backtest (factors already there are not added twice; if the factor has been analyzed, its direction follows the sign of the IC) and returns to the backtest
- Improved (new interface): the Data page is now a data center with four tabs by data type: Market data (download, CSV import and local library), Selection data (with its own universe choice, independent of the Stock selection page), Convertible bonds and Interest rates. Selection data is no longer downloaded on the Stock selection page; when the universe has no data yet, the Stock selection page and the Factor lab offer a "Download selection data" button that opens the matching tab with that universe selected
- New (new interface): missing data can be downloaded in place. When a factor or condition in the selection backtest or the Factor lab needs financial, dividend or risk data that is missing, the notice now has a Download button that fetches only that kind of data and shows progress right there (for risk data, with an estimate of how many days the daily quota requires), then reloads the data automatically. In the Timing workbench, when there is no market data yet, daily bars of the CSI 300 ETF (510300) can be downloaded as a sample, and when a rule uses interest-rate or spread conditions without rate data, the rates can be updated in place. Downloads run in the background and their progress is still shown after leaving and returning to the page; since BaoStock allows only one connection, only one download runs at a time
- New (new interface): backtest reports in the Timing workbench and on the Stock selection page now start with "Compared with the previous run": what changed in the strategy since the previous run in this session (e.g. "Oversold (buy below) 30 → 25", or "Strategy unchanged"), changes to the data, period, capital and costs, and CAGR and maximum drawdown before and after with the difference in percentage points. "Last 5 runs" lists the metrics and changes of the five most recent runs. The record is kept only while the app is running
- Fixed (new interface): in the four-step progress at the top of the Timing workbench and the Stock selection page, the text of the first step sat flush against its left edge, unlike the other three steps
- Improved: text in dark mode is slightly dimmer, and text in cards, dialogs, menus, input fields and lists is no longer pure white (chart text adjusted to match), making long reading sessions easier on the eyes
- Improved: long explanations on the Data page (AKShare source notes, rates and credit spreads), in the strategy editor (code mode, scaling in, AI condition types), and on the Paper trading and Asset allocation pages now show a single line; click "Details" for the full text and "Less" to collapse it again

## 2.6.0（2026-11-03）

### 更新内容
- 新增：设置页「界面」可在「经典」与「新版（预览）」之间切换。新版界面采用左侧导航，并将逐步把择时策略的设置、回测与验证集中到同一页；目前为预览版，可随时切回经典界面，策略、数据与模拟账户在两套界面中通用。设置页附有反馈入口（GitHub Discussions）。新版左侧栏沿用研报式版面（与正文同色的纸面、宋体栏目名、顶部显示当天日期），按「研究」「跟踪」「资料」分组，「模拟盘」旁显示全部账户待执行交易的笔数；窗口宽度小于 1100 像素时侧栏收成图标列，鼠标悬停显示栏目名称，点击底部箭头可展开；页面标题上方的小字改为所在栏目（如回测页显示「择时策略」），不再显示「第几步」；页面在窄宽度下的排版（单栏、按钮移到上方等）按侧栏以外的实际可用宽度切换；新版首页「继续上次的工作」改为该策略的四步进度（设置 → 回测 → 验证 → 模拟盘：是否已保存、回测收益、已做的检验项数、用它开设的模拟账户数），并标出建议的下一步，点击任一步可前往对应页面
- 新增（新版界面）：「择时工作台」，侧栏「择时策略」打开此页。策略的编写（策略模板、条件组件、自然语言描述、编写代码四种方式）、数据与区间、资金与费率、策略名称与保存集中在页面顶部的设置区，收起时显示为一行摘要；「开始回测」「导出策略」「导入方案」位于设置区右侧并随页面滚动。回测完成后设置区自动收起，报告显示在下方；修改设置时已写好的内容不会因回测而丢失，回测不会自动保存策略。页面顶部显示该策略的四步进度，点击「设置」展开设置区，点击「回测」运行或查看报告。载入已保存的策略时一并恢复其资金与费率。新版界面下，首页「开始新的工作」（模板、自然语言、代码三种方式）、「继续上次的工作」与「最近的报告」、导入方案、回测报告「下一步」中的参数优化、参数优化页「以最优参数回测」等入口均打开择时工作台，并带上对应的策略
- 新增（新版界面）：择时工作台的报告下方分为「回测报告」「验证」两个标签。「验证」左侧列出可信度检查、随机买卖对照、调仓日检验、参数优化、滚动优化及各自的完成情况，右侧显示选中的一项：前三项随回测自动完成并列出结果，参数优化与滚动优化直接使用设置区的数据、策略与资金，无需重新选择。优化完成后点击「以最优参数回测」，最优参数会填入策略设置并回到报告标签重新回测（不会自动保存）；报告「下一步」中的参数优化也会切换到「验证」标签。做过的检验记入首页「最近的报告」，重启软件后首页「继续上次的工作」的「验证」一步仍显示已完成的项数
- 修复：模拟盘定时任务正在运行时，在程序窗口中点击「更新全部账户」或「更新并运行」会同时进行第二次更新：两次都完整下载一遍数据、争用同一个 BaoStock 数据源，耗时成倍增加，偶尔还会因读到另一次正在写入的数据文件而报错「Parquet file size is 0 bytes」。现在同一时间只进行一次更新：另一处（定时任务或程序窗口）正在更新时，运行日志中显示提示并等其完成，之后通常几秒内即可完成。更新途中离开模拟盘页面也不再报错，更新会在后台照常完成
- 改进：选股模拟账户每天更新数据时，不再更新早已调出股票池的股票（在账户开始日减去预热期之前就已调出、此后不会再被选中）。以沪深300账户为例，需要更新的股票由约 490 只减至约 330 只，交易与收益不变
- 改进：分红数据的增量更新只重新下载上次检查那年至今年的分红（1～2 月连同去年），不再每天重下去年的分红，每只股票每次少一次请求；用到分红数据的选股模拟账户（如股息率因子）更新随之加快。连同上一条，沪深300股息率账户每天更新数据的 BaoStock 请求由约 1970 次减至约 1000 次，耗时约减半

### Changes
- New: Settings → Interface switches between "Classic" and "New (preview)". The new interface uses a sidebar and will gradually bring a timing strategy's settings, backtest and validation onto one page. It is a preview: you can switch back at any time, and strategies, data and paper accounts are shared by both. A feedback link (GitHub Discussions) is provided. The new sidebar keeps the report-style look (the same paper background as the page, serif section names and today's date at the top), groups pages under Research, Tracking and Reference, and shows the number of pending paper trades next to "Paper trading"; in windows narrower than 1100 px it collapses to icons, with names shown on hover and an arrow at the bottom to expand it. The small label above each page title now shows the section (e.g. "Timing strategies" on the Backtest page) instead of the step number. Narrow-width layouts (single column, buttons moved above the form, etc.) now follow the space left beside the sidebar rather than the whole window. On the new home page, "Pick up where you left off" now shows the strategy's four-step progress (Setup → Backtest → Validation → Paper trading: whether it is saved, the backtest return, how many checks have been run, and how many paper accounts use it), marks the suggested next step, and each step can be clicked to go there
- New (new interface): the Timing workbench, opened from "Timing strategies" in the sidebar. Writing the strategy (template, condition blocks, plain-language AI or code), data and period, capital and costs, and the strategy name and Save button are gathered in the settings area at the top, which collapses into a one-line summary; Run backtest, Export and Import plan sit to its right and stay in view as you scroll. When a backtest finishes the settings collapse and the report appears below; edits in progress are kept across runs, and running a backtest does not save the strategy. The strategy's four-step progress is shown at the top: click Setup to open the settings, or Backtest to run it or jump to the report. Loading a saved strategy also restores its capital and costs. In the new interface, Start something new on the home page (template, plain language or code), Pick up where you left off and Recent reports, importing a plan, Optimize parameters under Next steps in a report, and Backtest with best parameters on the Optimize page all open the Timing workbench with the corresponding strategy
- New (new interface): below the settings, the Timing workbench has two tabs, Backtest report and Validation. Validation lists the credibility assessment, random-timing comparison, rebalance-day test, parameter optimization and walk-forward optimization with their status on the left and shows the selected one on the right: the first three run automatically with the backtest and their findings are listed, while both optimizations use the data, strategy and capital from the settings without choosing them again. After optimizing, Backtest with best parameters puts the best parameters into the strategy settings and reruns the backtest on the report tab (without saving), and Optimize parameters under Next steps in the report switches to the Validation tab. Checks you have run are recorded with the home page's recent reports, so after a restart Pick up where you left off still shows how many checks have been done
- Fixed: clicking Update all accounts or Update & run while the scheduled paper-trading task was running started a second update at the same time. Both downloaded all the data and competed for the same BaoStock connection, taking far longer, and one could occasionally fail with "Parquet file size is 0 bytes" after reading a file the other was writing. Only one update now runs at a time: if the scheduled task or the app window is already updating, the run log says so and waits for it to finish, after which the update usually takes only a few seconds. Leaving the Paper page during an update no longer causes an error, and the update still finishes in the background
- Improved: stock-selection paper accounts no longer update, in their daily data update, stocks that left the stock pool long ago (before the account's start date minus the warm-up period, so they can no longer be selected). For a CSI 300 account this cuts the stocks to update from about 490 to about 330, with no change to trades or returns
- Improved: incremental dividend updates now re-download dividends only from the year of the last check to the current year (plus the previous year in January and February) instead of re-downloading last year's every day, saving one request per stock per update, so stock-selection paper accounts that use dividend data (such as the dividend-yield factor) update faster. Together with the change above, the daily update of a CSI 300 dividend-yield account drops from about 1,970 to about 1,000 BaoStock requests, roughly halving the time

## 2.5.0（2026-11-03）

### 更新内容
- 改进：首页的模拟账户区域在有两个及以上账户时改为「今天的模拟盘」摘要，显示全部账户待执行交易的合计笔数与执行日（已暂停的账户不计）；首页新增「模拟账户」一览表，列出各账户的类型、总资产、累计收益、待执行交易与状态（正常、运行失败、落后 n 个交易日、尚未运行、当天数据未发布、已暂停），需要处理的账户排在最前，点击一行打开模拟盘页并选中该账户。只有一个账户时首页显示不变
- 改进：模拟盘页改为「先列表、后详情」。页面顶部列出全部模拟账户（与首页同一张一览表）及「更新全部账户」按钮，点击一行即在下方显示该账户的详情，当前账户在表中高亮；原账户下拉框已取消。详情标题行只保留「更新并运行」，「暂停 / 恢复」与「删除」收进右侧「⋯」菜单（删除仍需确认）。已暂停的账户「更新并运行」不可点击，并提示恢复方法
- 改进：「多因子选股」流程步骤条「01 数据」下方的小字改为状态在前（如「已下载：沪深300」），窄窗口或英文界面下文字被截断时仍能看出是否已下载，鼠标悬停可查看全文

### Changes
- Improved: with two or more paper accounts, the home page now shows a "Paper trading today" summary with the total number of pending trades across accounts and when they execute (paused accounts are not counted), plus a new Paper accounts table listing each account's type, value, return, pending trades and status (OK, run failed, n trading days behind, not run yet, today's data pending, paused). Accounts that need attention are listed first, and clicking a row opens that account on the Paper page. With a single account the home page is unchanged
- Improved: the Paper page now lists first and shows details second. The top of the page lists all paper accounts (the same table as on the home page) with an "Update all accounts" button; clicking a row shows that account's details below and highlights it in the table, replacing the old account drop-down. The details header keeps only "Update & run"; Pause / Resume and Delete have moved into the ⋯ menu next to it (Delete still asks for confirmation). For a paused account, "Update & run" is disabled and a note explains how to resume it
- Improved: in the Stock selection flow, the note under step 01 Data now puts the status first (e.g. "Ready: CSI 300"), so it stays readable when truncated in narrow windows or in English; hover to see the full text

## 2.4.1（2026-11-02）

### 更新内容
- 修复：股票池中有尚未披露任何财报的股票（如新调入的次新股）时，「选股回测」报错「AttributeError: Can only use .dt accessor with datetimelike values」。已下载的数据无需重新下载，升级后即可正常回测

### Changes
- Fixed: Selection backtests failed with "AttributeError: Can only use .dt accessor with datetimelike values" when the stock pool contained a stock with no financial reports yet (such as a newly added listing). Data you have already downloaded works after the update; there is no need to download it again

## 2.4.0（2026-11-02）

### 更新内容
- 改进：「个股概览」「持仓诊断」从选股页移至新的「工具」页（报头右上角「设置」左侧，首页「开始新的工作」下方也有入口）。两项沿用原有的输入与结果，持仓诊断与选股页共用已载入的数据，不会重复载入；选股回测结果中点击入选股票打开个股概览的方式不变
- 改进：「多因子选股」流程顶部步骤条的「01 数据」改为打开选股页的「数据」标签页（选股所需的成分股、财务与排雷数据在此下载），下方小字显示当前股票池的数据是否已下载

### Changes
- Improved: Stock overview and Holdings check have moved from the Stock selection page to a new Tools page, reached from the header next to Settings or from below "Start something new" on the home page. Earlier inputs and results carry over, and Holdings check reuses the data the Stock selection page has already loaded instead of loading it again; clicking a pick in selection results still opens its stock overview
- Improved: in the Stock selection flow, step 01 Data in the header now opens the Data tab of the Stock selection page, where constituent, fundamental and risk-screen data are downloaded; the note under it shows whether data for the current universe has been downloaded

## 2.3.0（2026-11-02）

### 更新内容
- 改进：选股页「选股回测」改为与择时回测页一致的设置条布局。「开始回测」「导出策略」「导入方案」移到顶部右侧，设置较长时随页面滚动保持可见；全部设置收进一个折叠区，收起时显示一行摘要（因子 · 持有 · 调仓 · 条件 · 资金与费率），点击即可展开修改。回测完成后设置区自动收起并显示结果，回测出错时保持展开；策略名称与保存按钮移至设置区底部
- 改进：选股页的过滤条件不再把全部输入框一次排开，只显示已设置的条件，每行可单独删除；其余条件从「添加条件」菜单按组（价格与市值、财务排雷、可转债条件）添加，添加时预填建议值
- 改进：选股页「选股与调仓」只保留持有数量、调仓频率、排除 ST 股和过滤条件，保留前 M 名、空仓月份、最短上市天数、买入资金比例、分红处理收进「高级设置」；「因子与权重」的行业中性、市值中性同样收进「高级设置」。折叠区标题后列出改过默认值的项，有改动时自动展开
- 改进：选股页的页面说明、回测预热提示、大盘条件说明以及数据下载说明收为一行短句，点击「详细说明」可查看全文

### Changes
- Improved: the Backtest tab of the Stock selection page now uses the same setup bar as the timing Backtest page. Run backtest, Export and Import plan sit at the top right and stay visible while scrolling through long settings; all settings fold into one section that shows a one-line summary when collapsed (factors · holdings · rebalancing · conditions · capital & costs), and clicking it expands the settings. The section collapses automatically to show the results after a successful run and stays open if the run fails; the strategy name and Save button are now at the bottom of the settings
- Improved: selection filters no longer list every input at once. Only the filters in use are shown, each with its own remove button; others are added from the Add filter menu, grouped as Price & market cap, Financial risk screen and Convertible bond filters, with a suggested value filled in
- Improved: Selection & rebalancing now shows only the number of holdings, rebalance frequency, Exclude ST and filters; Keep within top M, months in cash, minimum days listed, capital used per buy and dividend handling move into Advanced settings, as do industry and size neutralization under factors. The section title lists any settings changed from their defaults and opens automatically when there are any
- Improved: the page introduction, warm-up note, market condition help and data download notes on the Stock selection page are shortened to one line; click Details to read the full text

## 2.2.0（2026-10-31）

### 更新内容
- 新增：多因子选股支持「调仓缓冲区（Buffer Rule）」。在选股页「选股与调仓」区域设置「保留前 M 名」（M >= N，默认留空为不设）：已持有的标的只要在下一期综合得分排名前 M 名即继续持有，跌出前 M 名才卖出，空出的名额从前 N 名中按得分依序补齐，有效降低边缘标的调仓磨损与换手率。回测引擎、平台导出（聚宽 / 掘金 / QMT）及独立 Python 脚本均完整支持并逐期名单严格对齐
- 新增：股票选股支持「最高股价」与「市值排名区间 / 排除微盘百分位」过滤。在选股页新增股票过滤条件：可设置最高股价（按不复权收盘价过滤，避免小资金因买不起高价股整手而闲置资金）、市值排名区间（从最小 = 1 起算）及排除市值最小百分位（如排除后 10% 微盘股）。底层在每日合格掩码计算，支持回测与脚本导出
- 新增：多因子选股模拟账户支持「定投（每期追加资金）」。新建选股模拟账户时支持设置每期追加金额与频率；底层自动识别追加资金到账日，并在调仓日前夕查看「次日待执行信号」时精准计算定投资金分配与加仓/补买股数
- 新增：AI 自然语言选股生成器补齐风控与过滤规则。选股 Schema 与提示词支持自动解析与增量修改保留前 M 名（keep_n）、空仓月份（skip_months）、回撤停手（drawdown_stop）、最高股价与市值排名条件
- 方案文件升级：使用了调仓缓冲区或股价/市值过滤的选股方案，导出为 .sqplan 方案文件时版本升级为 12（旧版软件导入提示更新），避免低版本误读忽略条件

### Changes
- New: rebalance buffer rule for multi-factor selection. In the Selection & rebalancing section of the Stock selection page, set "Keep within top M" (M >= N, default empty means disabled): existing holdings still ranked within the top M composite scores are kept, only sold when they fall outside top M, and remaining slots are filled from the top N in score order, significantly reducing turnover and trading friction. Supported across backtesting, platform export (JoinQuant / MyQuant / QMT), and standalone Python scripts with strictly aligned periodic lists
- New: maximum share price and market-cap rank / percentile filters for stock selection. Set maximum unadjusted share price (avoiding idle cash in small portfolios due to 100-share lots of high-priced stocks), market-cap rank ranges, and exclude smallest market-cap percentiles (e.g. skip bottom 10% micro caps). Evaluated daily on eligible masks, fully supported in backtests and script exports
- New: periodic cash contributions (DCA) for paper trading selection accounts. Create stock selection paper accounts with periodic contribution amounts and frequencies; arrival dates are recognized and next-day pending signal estimation accounts for incoming funds to size new and top-up buy orders
- New: AI natural language selection generator updated with new risk control and filter fields. Selection schema and prompts support parsing and modifying buffer rules (keep_n), cash months (skip_months), drawdown stop (drawdown_stop), price caps, and market-cap rankings
- Plan format updated: selection plans using rebalance buffers or stock price/market-cap filters export as version 12 .sqplan files (prompting updates in older software versions) to ensure reproducible backtests
## 2.1.0（2026-10-30）

### 更新内容
- 新增：多因子选股支持「净值回撤停手」。在选股页「大盘条件」区域设置「回撤停手（%）」（默认 0 为不启用）：当策略净值从历史高点回撤达到或超过设定比例时，收盘判定触发，下一个交易日开盘全部卖出清仓并进入空仓停手状态；停手期间跳过常规调仓。空仓期间，当股票池基准指数满足恢复条件（默认指数收盘价站上 20 日均线，若配置了大盘恢复条件则以其为准）时，停手解除并将历史最高点基准重置为当前净值，在随后的下一个常规调仓日恢复选股买入。回测引擎、模拟盘交易理由、方案文件（版本升至 11，旧版导入提示更新）、独立 Python 脚本以及聚宽 / 掘金 / QMT 平台导出均同步支持

### Changes
- New: drawdown stop for multi-factor selection. In the Market conditions section of the Stock selection page, set "Drawdown stop (%)" (default 0 means disabled): when strategy net asset value drops from its peak by or beyond the specified percentage, it triggers at the close, liquidating all holdings at the next open and pausing new purchases; regular rebalancing is skipped during the pause. While paused, once the universe benchmark index satisfies the recovery condition (by default index close > 20-day SMA, or custom market recovery conditions if specified), the stop is lifted, peak NAV is reset to the current value, and stock picking resumes on the following scheduled rebalance day. Supported across backtesting, paper trading reasons, plan files (version bumped to 11 with update prompts for older versions), standalone Python script export, and JoinQuant / MyQuant / QMT exports

## 2.0.0（2026-10-29）

### 更新内容
- 新增：多因子选股页「持仓诊断」标签。可逐只添加股票与股数、粘贴券商软件中复制的持仓表（自动识别代码 / 名称与股数），或读取模拟账户的股票持仓；持仓保存在本机。选择对照股票池（沪深300、中证500、上证50、全 A 股）后显示：持仓市值与各股占比、最大一只与前三只合计、有效持仓数（1 ÷ 各股占比的平方和）、行业分布（与股票池按总市值的占比对照）；总市值、市盈率（TTM）、市净率、股息率、ROE 在股票池当天成分股中的百分位，组合按市值加权；过去 244 个交易日的日收益相关系数矩阵与相关性最高的几对；假设按现在的股数过去一年一直持有（分红再投资）的市值走势、收益、年化波动率、最大回撤与 β，并与同金额的股票池全收益指数对照。本地缺少数据的股票可只下载这几只。只列出事实，不打分

### Changes
- New: Holdings check tab on the Stock selection page. Add stocks and share counts one by one, paste a holdings table copied from broker software (codes / names and share counts are recognized), or read a paper account's stock positions; holdings are saved on this computer. Against a chosen universe (CSI 300, CSI 500, SSE 50, all A-shares) it shows market value and weights, the largest and top-three positions, the effective number of holdings (1 ÷ sum of squared weights), industry mix (against the universe's market-cap weights), percentiles of market cap, P/E (TTM), P/B, dividend yield and ROE among the universe's constituents that day (weighted for the portfolio), the correlation matrix of daily returns over the past 244 trading days with the most correlated pairs, and the value, return, annualized volatility, max drawdown and beta had the current share counts been held over the past year (dividends reinvested), against the same amount in the universe's total return index. Missing data can be downloaded for just those stocks. Facts only, no score

## 1.9.0（2026-10-28）

### 更新内容
- 新增：多因子选股页「个股概览」标签。输入股票代码或名称，查看这只股票的市盈率（TTM）/ 市净率走势及当前值在本地历史中的百分位（只计正值，算法同择时条件「市盈率历史百分位」）、历年年报与最近一期的 ROE、毛利率、净利率、净利润与营收同比（附公告日）、逐年分红与股息率（BaoStock 漏记的分红按复权因子补上，与选股回测一致）、排雷指标（需下载排雷数据）；本地缺少的部分可只下载这一只。只列出事实，不打分。选股回测结果的「每期选股」中点击某一期，列出入选股票当天各因子的原始值与标准分（与选股时的计算一致），股票池为股票时再点击某只股票可打开它的概览
- 修复：提示条（如可信度检查）的上下内边距被主题样式覆盖为 0，文字紧贴背景边缘；现在上下各留 10 像素，行距加大

### Changes
- New: Stock overview tab on the Stock selection page. Enter a code or name to see the stock's P/E (TTM) and P/B history with the current value's percentile in local history (positive values only, same method as the P/E percentile timing condition), ROE, gross and net margins and profit / revenue growth from annual reports and the latest period (with announcement dates), dividends and yield by year (payouts missing from BaoStock are added from the adjustment factors, as in selection backtests) and risk indicators (needs risk data); missing local data can be downloaded for that stock alone. Facts only, no score. Clicking a period under Picks per period in selection results lists each pick's raw and standardized factor values that day (computed as in the selection); for stock universes, clicking a stock opens its overview
- Fix: notices (e.g. the credibility check) had their vertical padding overridden to zero by the theme, so text touched the edges of the background; they now have 10 px above and below and looser line spacing

## 1.8.0（2026-10-27）

### 更新内容
- 新增：多因子选股（股票与可转债）支持定投。选股页「资金与交易成本」新增「每期追加（元）」与每月 / 每周；追加的钱先留作现金，到下一个调仓日开盘再买：先卖落选、买新入选，剩下的按目标仓位补到继续持有的股票上（只补不减，不为凑权重卖出）；空仓月份、大盘空仓期间一直留作现金，恢复持仓时一起买。指标与择时回测的定投一致：总收益按累计投入、资金加权年化（XIRR）、累计投入，回撤、波动、夏普按扣除追加资金后的净值；基准为同样的资金与日期买入持有股票池指数，资产曲线加累计投入线。调仓日检验、AI 解读、导出 Python 脚本同样计入追加资金；选股的滚动优化仍按一次性投入计算（页面有提示），选股 / 组合模拟账户和导出到聚宽 / 掘金 / QMT 暂不支持。设了追加资金的选股方案文件，旧版软件导入时会提示先更新

### Changes
- New: dollar-cost averaging for multi-factor selection (stocks and convertibles). Capital & trading costs on the Stock selection page now takes a contribution per period (monthly / weekly). New money waits as cash until the next rebalance open: dropped stocks are sold, new picks bought, and what is left tops up the stocks still held toward their target weight (never trimmed to rebalance); during skipped months and market-exit periods it stays in cash and is invested when positions resume. Metrics match DCA timing backtests: total return against the total invested, money-weighted annual return (XIRR), total invested, and drawdown, volatility and Sharpe on the unit value with contributions removed; the benchmark buys and holds the universe index with the same amounts on the same dates, and the equity chart adds a total-invested line. The rebalance-day check, AI explanations and exported Python scripts include contributions; selection walk-forward still uses a lump sum (noted on the page), and selection / portfolio paper accounts and export to JoinQuant / MyQuant / QMT are not supported yet. Older versions ask to be updated when importing a selection plan file with contributions

## 1.7.0（2026-10-26）

### 更新内容
- 新增：多因子选股的排雷数据、排雷因子与排雷条件。「数据」标签页可勾选「同时下载排雷数据」（资产负债率、流动比率、经营现金流 / 净利润，来自 BaoStock 资产负债表与现金流量表，按首次公告日起生效）；勾选后显示按当前进度还需多少次请求、约几天。每只股票每个季度两次请求：2018 年起沪深300 约 1.8 万次，全 A 股约 33 万次（约 8 天，每天到上限自动停止，次日从断点继续）。下载后可使用三个新因子，并可在「选股规则」中设置资产负债率上限、流动比率下限、经营现金流 / 净利润下限（留空为不限；没有数据的股票不选；净利润为负时现金流比值没有意义，一并排除）。资产负债率由权益乘数换算：BaoStock 的资产负债率字段在 2024 年中报至 2025 年报期间被多除了 100。模拟盘、方案文件、导出 Python 脚本、自定义因子（p["debt_ratio"] 等）都支持；导出到聚宽 / 掘金 / QMT 在平台上选股暂不支持，可用「按名单调仓」。用到排雷因子或条件的方案文件，旧版软件导入时会提示更新
- 新增：择时条件「股债利差」与「股债利差历史百分位」（在「利率/利差」一组）。股债利差 = 100 / 市盈率 − 10 年期国债收益率（%），越高表示股票相对债券越便宜；市盈率为负时为空。需要数据里有市盈率（BaoStock 股票日线，或 AKShare 下载的常见宽基 ETF / 指数附带的指数估值，后者每月更新一次），并先在「数据」页下载利率数据（2015 年起）。历史百分位同市盈率百分位，区间开始前的数据只用来预热。暂不支持导出 Python 脚本和平台代码
- 修复：保存择时策略时没有记下资金与交易成本。回测页「资金与交易成本」下方新增「保存策略」，连同当前的资金与费率一起保存；之后在回测页、参数优化页选这个策略，或用它（以及选股页保存的选股策略）新建模拟账户时，自动填回保存时的设置。参数优化页「保存最优参数」、导入的方案文件也一并记下。策略页保存时不带资金（那里没有资金设置），重新保存同名策略时保留原来记下的
- 新增：多因子选股的「大盘条件」（选股页新的一节）。用股票池指数（沪深300 / 中证500 / 上证50；全 A 用上证指数，可转债用中证转债指数）的收盘价逐日判断：收盘满足「空仓条件」，下一个交易日开盘全部卖出，之后不调仓；空仓时收盘满足「恢复条件」，当天选股、下一个交易日开盘买回；不设恢复条件时，空仓条件不再满足就恢复。条件的写法与择时策略的条件积木相同，因为指数数据只有收盘价，可用均线、指数均线、MACD、RSI、N 日涨幅、乖离率、均线斜率、波动率、布林带。空仓期间的现金不计利息；可与空仓月份同时使用。不设大盘条件时结果不变。模拟盘、方案文件、导出到聚宽 / 掘金 / QMT 都支持（平台上用平台的指数行情计算）；用到大盘条件的方案文件，旧版软件导入时会提示更新。选股面板缓存会重建一次

### Changes
- New: risk data, risk factors and risk screens for multi-factor selection. Check "Also download risk data" on the Data tab (debt ratio, current ratio and operating cash flow / net profit from BaoStock's balance sheet and cash flow data, effective from the first announcement date); it then shows how many requests and about how many days remain. Two requests per stock per quarter: from 2018 about 18,000 for CSI 300 and 330,000 for all A-shares (about 8 days; the download stops at the daily cap and continues the next day). Afterwards three new factors are available, and Rules gains a maximum debt ratio, a minimum current ratio and a minimum operating cash flow / net profit (empty means no limit; stocks without data are skipped; loss-makers are excluded by the cash flow screen as the ratio is meaningless). The debt ratio is derived from the equity multiplier because BaoStock's debt-ratio field was divided by an extra 100 from the 2024 interim to the 2025 annual reports. Paper trading, plan files, exported Python scripts and custom factors (p["debt_ratio"] etc.) support them; exporting to JoinQuant / MyQuant / QMT for on-platform selection is not supported yet (use "follow picks"). Older versions ask to be updated when importing a plan file that uses them
- New: timing conditions "Equity risk premium" and "Equity risk premium percentile" (in the Rates / spreads group). Premium = 100 / P/E − 10Y government yield (%); higher means stocks are cheaper relative to bonds; empty when P/E is negative. Needs P/E in the data (BaoStock stock daily data, or the index valuation AKShare adds to common broad-index ETFs / indices, updated monthly) and rates downloaded on the Data page (from 2015). The percentile works like the P/E percentile; data before the range only warms it up. Not yet supported in exported Python scripts or platform code
- Fix: saving a timing strategy did not record the capital and trading costs. A "Save strategy" button under Capital & trading costs on the Backtest page now saves them with the strategy; picking the strategy on the Backtest or Optimize page, or opening a paper account with it (also with selection strategies saved on the Stock selection page), restores them. "Save best parameters" on the Optimize page and imported plan files record them too. Saving on the Strategy page has no capital settings to record and keeps what was recorded before under the same name
- New: market conditions for multi-factor selection (a new section on the Stock selection page). Checked daily on the close of the universe's index (CSI 300 / CSI 500 / SSE 50; the SSE Composite for all A-shares, the CSI Convertible Bond Index for convertibles): when the exit condition holds at the close, everything is sold at the next open and rebalancing stops; while in cash, when the re-entry condition holds, stocks are picked that day and bought at the next open; without a re-entry condition it is back in once the exit condition no longer holds. Conditions are built like timing-strategy conditions; index data has closes only, so SMA, EMA, MACD, RSI, N-bar change, BIAS, MA slope, volatility and Bollinger Bands are available. Cash earns no interest; works together with months in cash. Results without market conditions are unchanged. Paper trading, plan files and exports to JoinQuant / MyQuant / QMT support it (platforms use their own index prices); older versions ask to be updated when importing a plan file that uses it. The selection panel cache is rebuilt once

## 1.6.2（2026-10-26）

### 更新内容
- 新增：多因子选股的「空仓月份」（选股与调仓一栏，可多选）。这些月份不持股：上个月最后一个交易日收盘后清空名单、下一个交易日开盘全部卖出，空仓月最后一个交易日照常选股、下一个交易日开盘买回；空仓期间的现金不计利息。不论调仓频率（每月 / 每周 / 每 N 个交易日），空仓月前后的月份交界处都会调仓一次。不设空仓月份时结果不变。模拟盘、方案文件、导出到聚宽 / 掘金 / QMT 都支持；用到空仓月份的方案文件，旧版软件导入时会提示更新

### Changes
- New: "Months in cash" for multi-factor selection (under Selection & rebalancing, multiple choice). No stocks are held in these months: the list is emptied at the close of the previous month's last trading day and everything is sold at the next open; stocks are picked again at the close of the month's last trading day and bought at the next open. Cash earns no interest meanwhile. Whatever the rebalance frequency (monthly / weekly / every N trading days), there is always a rebalance at the month boundaries around these months. Results without months in cash are unchanged. Paper trading, plan files and exports to JoinQuant / MyQuant / QMT all support it; older versions ask to be updated when importing a plan file that uses it

## 1.6.1（2026-10-25）

### 更新内容
- 修复：多因子选股勾选「排除 ST」时，仍可能选入退市整理期的股票。数据源 BaoStock 在退市整理期不再把股票标为 ST，按市值从小到大选股时这类股票常排在最前。现在退市整理期（困境退市的股票最后一次被标为 ST 的次日到最后交易日）与 ST 一并排除。只影响全 A 股票池，沪深300、中证500、上证50 的股票在退市前早已调出指数

### Changes
- Fix: with "Exclude ST" checked, stock selection could still pick stocks in the delisting arrangement period, because BaoStock no longer flags them as ST during that period; small-cap selections often ranked them first. The delisting period (from the day after a distressed stock was last flagged ST to its last trading day) is now excluded together with ST. Only the All A-shares universe is affected; CSI 300, CSI 500 and SSE 50 stocks leave the index long before delisting

## 1.6.0（2026-10-22）

### 更新内容
- 新增：定投。回测页「资金与交易成本」中可填写每期追加金额（每月或每周第一个交易日到账，初始资金视为第一期），并新增两个策略模板：「定期定额定投」每期资金到账即买入；「估值定投」按市盈率历史百分位调整每期投入（默认低于 30% 投 2 倍、高于 70% 投 0.5 倍，少投的资金留作储备、低估时使用，储备按设定的年化收益计息，默认 2%，相当于放在货币基金）。设置追加金额后，总收益按累计投入计算，并显示资金加权年化收益率（XIRR）、累计投入与时间加权收益率；基准为同样的资金、同样的日期买入持有；最大回撤、波动率与夏普比率按扣除追加资金后的净值计算，追加的资金不会被当成收益或掩盖亏损。资金曲线增加累计投入线。参数优化、滚动优化（「延续持仓」方式）、单标的模拟账户与导出 Python 脚本也支持追加资金；模拟盘在追加日的前一天提醒转入资金，收益按累计投入计算；AI 解读按定投的口径（累计投入、XIRR）评价。初始资金最低可填 1000 元（原为 1 万元），方便小额起步的定投。暂不支持：多因子选股、选股与组合模拟账户、导出到聚宽 / 掘金 / QMT。用到定投的方案文件，旧版软件导入时会提示更新
- 新增：多因子选股的股票池「全 A 股」：沪深两市全部 A 股，按上市、退市日期每月确定当时在市的股票（含此后退市的，避免幸存者偏差）；交易日历用上证指数，基准为中证全指全收益指数（H00985）。数据量较大（2020 年起约 5400 只），受 BaoStock 每天 5 万次请求的限制，首次下载日线、财务与分红约需 3 天：每天下载到上限自动停止，次日再点下载从断点继续。暂不支持导出到聚宽 / 掘金 / QMT 在平台上选股，可用「按名单调仓」导出
- 改进：多因子选股处理股票退市（所有股票池）。最后交易日事先可知的（退市整理期结束、吸收合并停牌换股，即最后交易日距退市日不超过 15 天），持有的在最后一个交易日开盘卖出；停牌后才宣布退市的（交易类退市没有整理期）当时无法预知，不提前卖出。跌停或停牌卖不出、一直持有到退市日的，退市前为 ST、股价低于 1 元或简称带「退」的（困境退市）按 0 计价，其余（吸收合并、主动退市）按最后价格折为现金。之前退市股按最后价格一直挂在持仓里卖不出，资金无法再投入，困境退市的损失也被低估。**持有过退市股的回测结果会变化**：例如中证500 中市值最小的 10 只、每月调仓，2021 年起由 +0.6% 变为 −5.0%（持有过的 \*ST中天、鹏都农牧停牌后退市，按 0 计价）；沪深300、中证500 按市盈率倒数或低波动选股的结果不变
- 改进：选股数据（BaoStock）改为逐只下载，并按天统计请求次数。BaoStock 规定每天请求不超过 5 万次、不能多个连接同时访问，超过后 IP 会被暂停访问（当年第一次 6 小时，之后按次数累加）。当天请求接近上限时下载自动停止，已下载的数据保留，次日再次下载从断点继续；IP 已被暂停时立即停止并说明原因，不再反复重试。选股页的「并行连接数」设置随之去掉
- 修复：多因子选股按 IC / ICIR 加权、回看期超过 252 个交易日时，回测开始前只多取约 400 天数据，开头一段的权重实际用到的历史比设定短（如设为 504 天，第一年的调仓日只用到约 250 天）。现在按回看期多取数据；本地数据不够早时，在结果中提示受影响的调仓日数。回看期不超过 252 天的结果不变；导入的方案文件仍按其中记录的数据起点回测

### Changes
- New: dollar-cost averaging. On the backtest page, Capital & trading costs now takes a contribution per period (added on the first trading day of each month or week; the initial capital counts as the first installment), with two new templates: "Dollar-cost averaging" buys whenever a contribution arrives, and "Valuation-based DCA" scales each contribution by the P/E percentile (by default 2x below 30% and 0.5x above 70%; money held back is kept as a reserve for cheap periods and earns a set annual rate, 2% by default, like a money market fund). With contributions, total return is measured against the total invested, and the money-weighted annual return (XIRR), total invested and time-weighted return are shown; the benchmark invests the same amounts on the same dates and holds; maximum drawdown, volatility and Sharpe ratio use the unit value with contributions removed, so new money is neither counted as gains nor hides losses. The equity chart adds a total-invested line. Parameter optimization, walk-forward optimization (with "Keep positions"), single-asset paper accounts and exported Python scripts also support contributions; paper trading reminds you to transfer the money the day before and measures returns against the total invested; AI explanations judge DCA results by total invested and XIRR. Initial capital can now be as low as 1,000 (was 10,000), for DCA plans that start small. Not yet supported: multi-factor selection, selection and portfolio paper accounts, and exporting to JoinQuant / MyQuant / QMT. Older versions ask to be updated when importing a plan file that uses DCA
- New: an "All A-shares" universe for multi-factor selection: every A-share on the Shanghai and Shenzhen exchanges, with membership set monthly from listing and delisting dates (stocks delisted later are included, avoiding survivorship bias); the trading calendar is the SSE Composite and the benchmark is the CSI All Share total return index (H00985). The data is large (about 5,400 stocks from 2020); with BaoStock's limit of 50,000 requests a day, the first download of daily bars, financials and dividends takes about 3 days: it stops at the limit each day and resumes from there when you download again the next day. Selecting on JoinQuant / MyQuant / QMT is not supported for it yet; use the "follow picks" export
- Improved: multi-factor selection now handles delistings (all universes). When the last trading day is known in advance (the end of a delisting period, or a merger's share-swap suspension, i.e. delisting within 15 days of the last trade), a held stock is sold at the open of its last trading day; stocks delisted only after a suspension (trading-based delistings without a delisting period) could not have been foreseen and are not sold early. If it is limit-down or suspended and still held on the delisting date, it is written off when it was ST, below 1 yuan or renamed with 退 beforehand (distressed delisting), and otherwise (mergers, voluntary delistings) settled in cash at the last price. Previously a delisted stock stayed in the portfolio at its last price, unsellable, locking up the cash and understating losses from distressed delistings. **Backtests that held delisted stocks will change**: for example, the 10 smallest CSI 500 stocks rebalanced monthly from 2021 go from +0.6% to −5.0% (\*ST Zhongtian and Pengdu Agriculture were delisted after suspensions and are written off); CSI 300 and CSI 500 earnings-yield and low-volatility selections are unchanged
- Improved: stock-selection data (BaoStock) is now downloaded one stock at a time, with requests counted per day. BaoStock allows 50,000 requests a day and no concurrent connections, and suspends the IP beyond that (6 hours the first time in a year, longer after that). The download stops when today's requests near the limit, keeping what was downloaded, and resumes from there the next day; if the IP is already suspended it stops at once with an explanation instead of retrying. The "parallel connections" setting on the selection page is removed
- Fix: with IC / ICIR weighting and a lookback longer than 252 trading days, only about 400 days of data before the start were loaded, so early rebalances used less history than configured (with 504 days, the first year used only about 250). Enough data for the lookback is now loaded; when local data does not reach back far enough, the result notes how many rebalance dates are affected. Results with lookbacks up to 252 days are unchanged; imported plan files still use the data start they recorded

## 1.5.1（2026-10-19）

### 更新内容
- 新增：完成 10 次回测（择时或选股）后，询问一次是否愿意在 GitHub 上点星或支持开发；选「以后再说」时过一段时间再询问一次，选「不再提示」或打开了链接后不再询问。设置页「关于」中也有这两个链接
- 修复：多因子选股「载入已保存的选股策略」没有恢复保存时的初始资金与费率。现在保存策略时一并记下，载入时恢复；此前保存的策略没有记录，载入时保持当前设置，重新保存一次即可
- 修复：按加法复权提示重新下载数据后，回测页仍选着旧数据。现在下载同一标的（同一数据源、周期、复权）且区间覆盖旧数据时，旧数据被替换，回测页等处自动改用新数据；数据选择框中加法复权的数据标为「后复权（加法）」

### Changes
- New: after 10 backtests (timing or stock selection), SimpleQuant asks once whether you would like to star it on GitHub or support its development. "Maybe later" asks again much later; "Don't ask again" or opening a link stops the prompt for good. The links are also in Settings → About
- Fix: loading a saved stock selection strategy did not restore its starting capital and costs. They are now saved with the strategy and restored on load; strategies saved earlier keep the current settings until saved again
- Fix: after downloading again as the additive-adjustment notice suggests, the backtest page still used the old data. A new download of the same symbol (same source, frequency and adjustment) whose range covers an older dataset now replaces it, and pages that had the old data selected switch to the new one; additively adjusted data is labelled "Back-adjusted (additive)" in data pickers

## 1.5.0（2026-10-18）

### 更新内容
- 改进：多因子选股（沪深300、中证500、上证50）的基准改用全收益指数（H00300、H00905、H00016，中证指数官网，分红再投资）。之前用的是价格指数，不含分红，而策略收益含分红再投资，超额收益每年约多算一个股息率（沪深300 约 2%～3%）。**超额收益会变小**：例如沪深300 中按市盈率倒数选 10 只、每月调仓，2022 年起基准由 −11.4% 变为 +0.4%，超额收益由 +69.3% 变为 +57.5%；中证500 同样做法 2020 年起超额收益由 +13.4% 变为 −2.1%。策略本身的收益不变。全收益指数在更新数据时一起下载，已有数据第一次载入时自动补下载；没下载到时退回价格指数并提示。模拟盘资产曲线中已记录的基准一并改为全收益指数。可转债的基准仍为中证转债指数
- 改进：AKShare 数据源的股票与 ETF 复权一律改为等比复权（分红再投资，与 BaoStock、多因子选股一致）：股票为东方财富不复权价 × BaoStock 复权因子，ETF 由不复权价与新浪累计分红计算。之前用的是东方财富自带的复权价，属于加法复权（复权价 = 不复权价 + 上市以来的累计分红），每天的涨跌幅被压缩，分红越多越明显：红利 ETF 510880 的单日涨跌只有真实的约三分之二，2015 年起持有收益由 +68.6% 变为 +101.5%；510300 2013 年起由 +99.6% 变为 +109.2%；159915 基本不分红，不变。按百分比的止损、持仓收益率、波动率因此更准确。**择时回测的结果会变化**。已下载的数据保持不变，回测时提示「加法复权」，在「数据」页勾选「忽略本地已有数据，重新下载」即可更新；取不到复权因子时（如北交所股票）仍用东方财富的复权价并提示。已有的择时模拟盘账户保持原来的加法复权（不改写已有成交），新开的账户用等比复权。导出的 Python 脚本同样改为等比复权。方案文件记录复权算法，导入时与本机数据不同会提示
- 改进：择时回测按真实股价凑 100 股一手（与多因子选股相同）。复权数据下载时附带不复权收盘价（AKShare、BaoStock 日线），下单时按真实股价计算能买几手，成交明细、期末持仓、模拟盘信号显示真实股数和成交价（K 线图上的买卖点仍按复权价）。之前按复权价凑整手，后复权价远高于实际的标的一手所需资金被高估：例如贵州茅台后复权价约为实际的 6.5 倍，30 万元资金按复权价一手要 73 万元、无法买入，现在按实际约 1100 元一股可以买入 200 股；中国银行的收益基本不变，但成交明细由「15000 股 × 6.34 元」变为实际的「27100 股 × 3.51 元」。调仓时持仓与目标相差不足一手不买卖，避免为零头支付最低佣金。较早下载、没有不复权价的数据仍按复权价计算，重新下载即可；已有的模拟盘账户保持原来的方式。导出的 Python 脚本同样按真实股价计算

### Changes
- Improved: the benchmark for multi-factor selection (CSI 300, CSI 500, SSE 50) is now the total return index (H00300, H00905, H00016 from the CSI website, dividends reinvested). It used to be the price index, which excludes dividends while the strategy reinvests them, so excess return was overstated by roughly the dividend yield each year (about 2–3% for CSI 300). **Excess returns get smaller**: for example, the top 10 CSI 300 stocks by earnings yield, rebalanced monthly from 2022, now have a benchmark of +0.4% instead of −11.4% and an excess return of +57.5% instead of +69.3%; the same strategy on CSI 500 from 2020 goes from +13.4% to −2.1% excess. Strategy returns themselves are unchanged. The total return index is downloaded with data updates, and fetched automatically the first time existing data is loaded; if it cannot be downloaded, the price index is used with a note. Benchmarks already recorded in paper-trading equity curves are switched to the total return index as well. Convertible bonds still use the CSI Convertible Bond Index
- Improved: stock and ETF adjustment from the AKShare source is now always proportional (dividends reinvested, matching BaoStock and stock selection): stocks are Eastmoney raw prices × BaoStock adjustment factors, and ETFs are rebuilt from raw prices and Sina cumulative dividends. Eastmoney's own adjusted prices, used until now, are additive (adjusted price = raw price + cumulative dividends since listing), which compresses daily percentage moves, more so the more dividends were paid: the dividend ETF 510880 showed only about two thirds of its real daily moves, and buy-and-hold from 2015 goes from +68.6% to +101.5%; 510300 from 2013 goes from +99.6% to +109.2%; 159915 pays almost no dividends and is unchanged. Percentage stop-losses, position returns and volatility are therefore more accurate. **Timing backtest results will change.** Data already downloaded is kept as it is, with an "additive" note in backtests; re-download it on the Data page (tick "Ignore local data and re-download") to update. When the factors are unavailable (e.g. Beijing Stock Exchange stocks), Eastmoney's adjusted prices are still used, with a note. Existing timing paper-trading accounts keep additive adjustment (their recorded fills are not rewritten); new accounts use proportional adjustment. Exported Python scripts use proportional adjustment as well. Plan files record the adjustment method, and importing one onto data with a different method shows a note
- Improved: timing backtests size 100-share lots at the real share price (as stock selection already does). Adjusted data now comes with the unadjusted close (AKShare and BaoStock daily bars), orders are sized by how many lots the real price allows, and the fill list, final positions and paper-trading signals show real share counts and prices (trade markers on the price chart stay on the adjusted price). Lots used to be sized at the adjusted price, which overstated the cost of a lot when back-adjusted prices are far above the real ones: Kweichow Moutai's back-adjusted price is about 6.5 times the real price, so with 300,000 CNY one lot "cost" 730,000 and nothing was bought, whereas now 200 shares at about 1,100 CNY are bought; Bank of China returns barely change, but the fill list shows the real "27,100 shares × 3.51" instead of "15,000 × 6.34". When rebalancing, differences smaller than one lot are left alone to avoid paying the minimum commission on odd shares. Data downloaded earlier without unadjusted prices still uses the adjusted price until re-downloaded; existing paper-trading accounts keep the old behaviour. Exported Python scripts size lots the same way

## 1.4.0（2026-10-17）

### 更新内容
- 改进：择时规则用到「市盈率 / 市净率历史百分位」时，所选回测区间开始前的数据只用于计算指标、不交易，收益与交易仍从区间开始日计算。之前百分位只用区间内的数据计算，第 1 年没有百分位，回看年数也凑不满；例如 510300「百分位低于 20 买入、高于 80 卖出」，2020 年起的收益由 +12.9% 变为 +48.8%。回测、批量回测、参数优化（含样本外检验）与滚动优化都按此计算；区间开始前的估值数据不足回看年数时会提示。没有用到估值百分位的策略，结果不变
- 新增：可信度检查加入「调仓日检验」。定期调仓的策略（动量轮动、定比再平衡、多因子选股）结果可能取决于调仓恰好落在哪一天：规则与区间不变，把调仓日依次错开 1 ~ N−1 个交易日重新回测（N 为调仓间隔，最多 20 种），列出总收益与最大回撤的范围、中位数和当前结果的排名；当前结果明显高于中位数时警告。例如 510300 + 510500 动量轮动（回看 20、每 5 天调仓），2014 年起当前结果 +267%，错开调仓日后为 +131%～+224%，中位数 +141%。择时回测在报告显示后自动进行；选股回测较慢，在可信度检查中点「调仓日检验」进行，可随时停止

### Changes
- Improved: when a timing rule uses the P/E or P/B percentile, data before the chosen backtest start is used only to compute indicators, with no trading; returns and trades still count from the start date. Previously the percentile used only data inside the range, so there was none in the first year and the lookback was never full; for example, 510300 "buy below the 20th percentile, sell above the 80th" from 2020 goes from +12.9% to +48.8%. Single and batch backtests, optimization (including the out-of-sample check) and walk-forward all work this way, with a note when the valuation data before the start is shorter than the lookback. Results of strategies that do not use valuation percentiles are unchanged
- New: a "rebalance-day test" in the credibility assessment. Strategies that rebalance on a schedule (momentum rotation, fixed-weight rebalancing, multi-factor selection) can depend on which day the rebalance happens to fall: with the same rules and period, the rebalance days are shifted by 1 to N−1 trading days (N = the rebalance interval, at most 20 variants) and re-run, showing the range and median of total return and maximum drawdown and where the current result ranks, with a warning when it is well above the median. For example, 510300 + 510500 momentum rotation (20-bar lookback, every 5 bars) from 2014 returns +267%, versus +131% to +224% (median +141%) with shifted rebalance days. Timing backtests run the test automatically after the report appears; selection backtests are slower, so click "Rebalance-day test" in the credibility assessment (it can be stopped at any time)

## 1.3.0（2026-10-15）

### 更新内容
- 新增：可转债「强赎触发天数」——近 30 个交易日中转股价值不低于 130（正股收盘价不低于转股价的 130%）的天数。强赎提示性公告没有历史数据，以此近似：多数转债满 15 天即可强赎，2018–2026 年的强赎公告中约 97% 在公告日已达到 15 天。可作为因子（「强赎触发天数（近 30 日）」），也可作为选股条件「强赎触发天数上限」（默认不限，原有结果不变）；自定义因子可用字段 `call_days`
- 用到强赎触发天数的选股方案文件，1.2.1 及以前的版本导入时会提示先更新软件

### Changes
- New: "call-trigger days" for convertible bonds — the number of the last 30 trading days on which the conversion value was 130 or more (stock close at least 130% of the conversion price). Call warnings have no history, so this approximates them: most bonds can be called after 15 such days, and about 97% of 2018–2026 call notices had reached 15 on the notice date. Available as a factor ("Call-trigger days (last 30)") and as the filter "Max call-trigger days" (no limit by default, so existing results are unchanged); custom factors can use the field `call_days`
- Selection plan files that use call-trigger days ask version 1.2.1 and earlier to update first

## 1.2.1（2026-10-13）

### 更新内容
- 改进：多因子选股页载入更快。建立选股数据（股票池全部成分股的价格、财务与分红）的计算加快一倍以上（沪深300 2022 年起：约 27 秒 → 约 11 秒）；建好的数据保存在数据目录的 `data_cache/panel_cache` 中，之后重新打开软件、进入选股页约 1 秒即可载入。数据更新或软件升级后自动重建；最多保留最近使用的 3 份（每份约 40～80 MB）
- 改进：择时规则用到「市盈率 / 市净率历史百分位」时，如果所选回测区间开始前还有估值数据，回测页与参数优化页会提示：百分位仅使用区间内的数据计算（第 1 年没有百分位），并列出区间内的年数、回看年数与未参与计算的年数；将开始日期提前即可按完整的回看年数计算

### Changes
- Improved: the stock selection page loads faster. Building the selection data (prices, financials and dividends of every constituent) is more than twice as fast (CSI 300 from 2022: about 27 s → about 11 s), and the result is saved in `data_cache/panel_cache` in the data folder, so after restarting the app the selection page loads in about a second. It is rebuilt automatically after a data update or an upgrade; the 3 most recently used copies are kept (about 40–80 MB each)
- Improved: when a timing rule uses the P/E or P/B percentile and valuation data exists before the chosen backtest start, the backtest and optimization pages note that the percentile is computed only from data inside the range (none in the first year), listing the years inside the range, the lookback and the years left unused; move the start date earlier to use the full lookback

## 1.2.0（2026-10-13）

### 更新内容
- 新增：多因子选股的「AI 因子挖掘」标签页：AI 每轮提出一批因子，软件只用区间前段的「挖掘期」评估（IC、t 值、与已有因子的相关性），把结果反馈给 AI 改进或换方向；全部轮次结束后，才对入选因子计算一次区间末段「检验期」的表现，并与现有最好的几个因子、两者的等权合成并排比较。可设轮数、每轮因子数、检验期比例、入选门槛和挖掘方向；入选因子可一键保存为自定义因子
- 新增：AI 因子挖掘的可信度检查：列出一共试了多少个因子及相应的多重检验门槛，入选因子是否通过检验期（IC 同号且不低于挖掘期的一半），以及是否胜过现有因子
- AI 因子挖掘中 AI 写的代码会在本机自动运行：运行前做严格检查（不允许 import、读写文件等），并在截到较早日期的数据上重算一遍，用到未来数据的因子不会入选
- 新增：AI 因子挖掘的「导出挖掘记录」（Markdown 文件：设置、两段区间、可信度检查、全部候选的结果与代码、模型每轮的说明）；入选因子表增加「达到门槛」（挖掘期 |t| 达到多重检验门槛）和「通过检验期」两列；判为「覆盖不足」的因子会写明实际覆盖率，下一轮 AI 据此修改代码
- 改进：桌面窗口里的文字（说明、表格、代码等）可以选中复制
- 改进：界面字体统一：标题仍为宋体，正文、表格与普通数字统一为无衬线字体，等宽字体仅用于代码；部分说明与提示改为更正式的表述
- 修复：DeepSeek 等服务繁忙时会一直保持连接而不回复，AI 功能可能卡住很久。现在每次调用 AI 最多等 5 分钟（设置里的超时更长时按设置），超时提示稍后再试；AI 因子挖掘在等待时显示已等秒数，点「停止」立即生效

### Changes
- New: an "AI factor mining" tab in multi-factor selection: each round the AI proposes a batch of factors, the software evaluates them on the early "mining period" only (IC, t-statistic, correlation with existing factors) and feeds the results back so the AI can refine them or change direction. Only after the last round are the accepted factors measured once on the held-out "test period" at the end of the range, side by side with the best existing factors and equal-weight composites of both. Rounds, factors per round, test share, acceptance thresholds and a search direction can be set; accepted factors can be saved as custom factors with one click
- New: a credibility assessment for factor mining: how many factors were tried and the matching multiple-testing threshold, whether the accepted factors held up in the test period (same sign and at least half of the mining IC), and whether they beat the existing factors
- Factor code written by the AI during mining runs automatically on this computer: it is strictly checked first (no imports, no file access, etc.) and recomputed on data cut off at earlier dates; factors that use future data are rejected
- New: "Export mining record" for factor mining (a Markdown file with the settings, both periods, the credibility assessment, every candidate's results and code, and the model's notes); the accepted-factor table gains "Passes threshold" (mining |t| reaches the multiple-testing threshold) and "Held up in test" columns; factors rejected for low coverage now state their actual coverage, so the AI can fix the code in the next round
- Improved: unified typography: headings stay serif; body text, tables and ordinary numbers use one sans-serif font, and monospace is used only for code. Some descriptions and hints were reworded more formally
- Improved: text in the desktop window (notes, tables, code) can now be selected and copied
- Fixed: services such as DeepSeek keep the connection open without replying when busy, so AI features could hang for a long time. Each AI call now waits at most 5 minutes (or the timeout in Settings if longer) and then asks you to try again later; factor mining shows how long it has been waiting, and Stop takes effect immediately

## 1.1.0（2026-10-11）

### 更新内容
- 新增：条件组件的「交易节奏」：每个大于 / 小于条件可以设「连续 K 线数」（连续 N 根 K 线都满足才成立，可过滤一两天的假突破）；可设「卖出后多少根 K 线内不再买入」；可开启「分批建仓」：仓位分成几份，满足买入条件时先买一份，之后在比上次买入时上涨或下跌一定幅度、或买入条件再次满足时再加一份。这些设置可用于参数优化，回测、模拟盘、方案文件、Python 脚本以及导出到聚宽 / 掘金 / QMT 的结果逐笔一致；用一句话生成策略（AI）时也能识别「连续 3 天」「卖出后 10 天内不买」「越跌越买」等说法。用到这些设置的方案文件需要本版本或更新的版本才能导入
- 新增：估值百分位条件「市盈率历史百分位」「市净率历史百分位」：当前估值在过去 N 年里的位置（0 = 最低，100 = 最高）。AKShare 下载沪深300、中证500、上证50 等常见宽基 ETF / 指数时，附带所跟踪指数的市盈率（TTM）和市净率（乐咕乐股，每月更新），数据库中标为「含指数估值」；BaoStock 股票日线逐日提供。已下载的 ETF / 指数需重新下载才会带上估值
- 新增：回测「可信度检查」的随机买卖对照：把已平仓交易的买卖时机随机打乱 1000 次（笔数、每笔持有时间不变），看策略好于多少比例的随机结果，判断收益来自买卖时机还是持有期间的整体涨跌
- 新增：参数优化结果的「最优参数逐年排名」：最优参数在每个自然年的收益排在所有组合的第几名、当年中位数和最好的组合；可信度检查在最优参数多数年份排不进前一半时警告
- 新增：用一句话生成策略（AI）的结果逐条标出「状态」条件（大于 / 小于，每根 K 线都检查）和「事件」条件（上穿 / 下穿，只在穿越当天成立）并说明区别；描述里说「上穿 / 金叉」但生成的是大于 / 小于（或反过来）时提醒；同一段描述再次生成的规则与上一次不同时，提示描述可能有歧义并列出上一次的规则
- 改进：回测报告注明数据来源（如「东方财富 · 后复权」）；下载时东方财富无法连接、改用新浪财经的，数据页会说明；股票数据改用新浪（等比复权，与东方财富的加法复权口径不同）时，回测与参数优化页会提示
- 改进：设置页不再直接显示本机路径（AI 设置文件、数据目录），改为「打开所在文件夹」按钮，鼠标悬停时显示路径，录屏和截图时不会露出
- 修复：点击「运行回测」后，新结果出来前会闪现上一份报告
- 修复：参数优化图的悬停提示把参数值显示成「-8.00000」这样的 6 位有效数字

### Changes
- New: "Trade pacing" in condition blocks: each > / < condition can require several bars in a row (filters out one- or two-day false breakouts); a cooldown blocks new buys for N bars after a sell; and "Scale in" splits the position into parts, buying one part when the buy conditions are met and adding one part after the price rises or falls by a set % from the last buy, or when the buy conditions are met again. These settings can be optimized, and backtests, paper trading, plan files, Python scripts and JoinQuant / MyQuant / QMT exports match trade for trade; the AI rule generator understands phrases such as "3 days in a row", "no buying for 10 days after a sell" and "buy more as it falls". Plan files using these settings need this version or later
- New: valuation percentile conditions "P/E percentile" and "P/B percentile": where the current valuation sits within the past N years (0 = lowest, 100 = highest). AKShare downloads of common broad-index ETFs / indices such as CSI 300, CSI 500 and SSE 50 now include the tracked index's P/E (TTM) and P/B (Legulegu, updated monthly), marked "with index valuation" in the library; BaoStock stock data has them daily. Re-download existing ETF / index data to get the valuation
- New: random-timing comparison in the backtest credibility assessment: the timing of the closed trades is shuffled 1,000 times (same number of trades and holding periods) to show what share of random results the strategy beats, i.e. whether returns come from timing or simply from the market move while holding
- New: "Best parameters, year by year" in optimization results: the rank of the best parameters among all combinations in each calendar year, with that year's median and best; the credibility assessment warns when they miss the top half in most years
- New: the AI rule generator now marks each condition as a "state" (> / <, checked on every bar) or an "event" (crosses above / below, true only on the day of the cross) and explains the difference; it warns when the description says "crosses" but the rule uses > / < (or the reverse), and when the same description produces a different rule than last time, showing the previous rule
- Improved: backtest reports state the data source (e.g. "Eastmoney · back-adjusted"); the Data page notes when Eastmoney was unreachable and Sina Finance was used; backtest and optimization pages warn when stock data came from Sina (proportional adjustment, unlike Eastmoney's additive adjustment)
- Improved: Settings no longer shows local paths (AI settings file, data folder) directly; an "Open folder" button shows the path on hover, so it stays out of screen recordings and screenshots
- Fixed: the previous report flashed briefly after clicking Run backtest, before the new results appeared
- Fixed: optimization chart tooltips showed parameter values padded to six significant digits, such as "-8.00000"

## 1.0.0（2026-10-11）

### 更新内容
- 新增：多因子选股的「因子加权方式」增加「机器学习」：以所选因子为特征、未来持有期收益的排名为目标，在每个调仓日只用当时已知的数据训练模型（默认 3 年滚动窗口，最多每 20 个交易日重新训练），以模型的预测值选股。可选岭回归、K 近邻、随机森林、梯度提升树四种模型，均在本机计算，无需额外安装，结果可复现。结果页新增样本外 IC 对比（模型、ICIR 加权与各单因子）和因子重要性；可信度检查提示样本外 IC 不为正、训练集 IC 远高于样本外 IC（过拟合）、模型不如 ICIR 加权等情况。机器学习的参数可用于滚动优化，策略可开设模拟账户、导出方案文件与 Python 脚本（导出到聚宽 / 掘金 / QMT 时请用「按名单调仓」）。含机器学习设置的方案文件需要本版本或更新的版本才能导入
- 修复：东方财富无法连接、ETF 改用新浪财经下载时，复权价没有处理份额拆分与折算（如 510500 在 2015-04-15 单日 +249%、2022-08-29 单日 -13%）。现在按新浪复权表标出的日期和当天价格跳空推算比例；仍有无法解释的跳空时不使用新浪数据并提示稍后重试。此前用新浪下载过拆分过的 ETF 复权数据的，请在数据页重新下载
- 修复：自定义因子或代码策略运行出错时，错误信息里附带的那一行代码有时是另一段代码的（先后试算过几段代码后，较早那段出错时显示了后来那段的同一行号）；行号本身是对的

### Changes
- New: "Machine learning" as a factor weighting method in stock selection. The chosen factors are features and the rank of the next holding-period return is the target; on every rebalance date a model is trained only on data known at the time (3-year rolling window by default, retrained at most every 20 trading days) and its predictions pick the stocks. Choose ridge regression, k-nearest neighbors, random forest or gradient boosting; everything runs locally with no extra install and is reproducible. Results add an out-of-sample IC comparison (model, ICIR weighting, single factors) and factor importance; the credibility check flags non-positive out-of-sample IC, overfitting (training IC far above out-of-sample IC) and models that do worse than ICIR weighting. Model parameters can be walk-forward optimized, and such strategies can be paper traded and exported as plan files or Python scripts (use "follow picks" for JoinQuant / MyQuant / QMT). Plan files with machine-learning settings need this version or later
- Fixed: when Eastmoney is unreachable and ETF data comes from Sina Finance, adjusted prices ignored share splits (e.g. 510500 showed +249% on 2015-04-15 and -13% on 2022-08-29). Split ratios are now inferred from the price gap on the dates in Sina's adjustment table; if an unexplained gap remains, the Sina data is rejected with a message to retry later. Re-download adjusted ETF data previously fetched from Sina for funds that had splits
- Fixed: when a custom factor or code strategy failed, the source line quoted in the error could come from different code (after several snippets had been run, an error in an earlier one showed the same line number of a later one); the line number itself was right

## 0.3.0（2026-10-10）

### 更新内容
- 不再提供 Intel 芯片 Mac 的安装包：0.2.5 是最后一个支持 Intel Mac 的版本，已安装的可以继续使用。以后的版本在新版本没有本系统安装包时，设置页的「检查更新」会说明情况，不再显示为出错
- 改进：多因子选股回测的「运行日志」显示股票或转债名称（如「搜特转债(128100) 停牌或开盘跌停，无法卖出」），与成交记录一致；此前只显示代码
- 新增：用一句话描述自定义因子（AI）：在选股页「自定义因子」中描述计算思路（如「近 20 天上涨日成交额占总成交额的比例」），由大模型写出 factor(p) 代码，并列出无法用现有数据计算的部分；可勾选「在编辑器中的代码基础上修改」。生成的代码不会自动运行，填入编辑器、阅读后点击「试算」才在本机运行；生成时会检查偷看未来（shift(-n)、bfill 等）、不存在的字段、import 与读写文件，发现问题先让模型修正
- 改进：自定义因子编辑器在代码用到未来数据（shift(-n)、bfill、rolling(center=True)）或不存在的字段时，在编辑器下方提示
- 改进：AI 解读回测结果（择时回测与多因子选股回测）时，除汇总指标外还参考交易明细：最好与最差的几笔交易、按标的的盈亏、去掉最好几笔后的收益与重抽样区间，以及期末未平仓持仓的浮动盈亏（胜率、盈亏比只统计已平仓交易，期末浮亏较大时会指出）；并说明回测已扣除所设的手续费、印花税和滑点
- 改进：回测「可信度检查」新增期末未平仓提示（择时回测、多因子选股回测、参数优化结果）：期末仍持有的仓位按最后收盘价计浮亏达到初始资金的 3% 时警告，并列出已平仓交易的合计收益（胜率与盈亏比只统计已平仓交易）；收益一半以上是尚未兑现的浮盈时也会说明

### Changes
- Intel Macs are no longer supported: 0.2.5 is the last version built for them, and installed copies keep working. From now on, when a newer release has no package for your system, "Check for updates" in Settings explains this instead of reporting an error
- Improved: the Log tab of the selection backtest shows stock and bond names (as in Fills) instead of codes only
- New: describe a custom factor in plain language (AI): on the Custom factors tab of the Selection page, describe how it is computed (e.g. "the share of the last 20 days' trading value that came on up days") and the model writes the factor(p) code and lists anything the available data cannot compute; tick "Modify the code in the editor" to change existing code. Generated code never runs by itself: it is placed in the editor and runs on this computer only when you click Trial run. Generation checks for look-ahead (shift(-n), bfill and similar), unknown fields, imports and file access, and asks the model to fix them first
- Improved: the custom factor editor warns below the code when it uses future data (shift(-n), bfill, rolling(center=True)) or a field that does not exist
- Improved: the AI explanation of backtest results (timing and multi-factor selection) now looks beyond the summary metrics at the trades: the best and worst trades, P&L by security, the return without the top trades and the bootstrap range, and the unrealized P&L of positions still open at the end (win rate and profit factor cover closed trades only, so a large open loss is pointed out); it also knows the results are already net of the commission, stamp duty and slippage you set
- Improved: the credibility assessment (timing and selection backtests, optimization results) now covers positions still open at the end: it warns when their unrealized loss at the last close reaches 3% of starting capital and shows what the closed trades made (win rate and profit factor cover closed trades only); it also points out when more than half of the return is an unrealized gain

## 0.2.5（2026-10-09）

### 更新内容
- 新增：多因子选股方案文件：在选股回测的「导出」菜单保存股票池、因子与权重、选股规则、区间与费率（可附带回测结果），在另一台电脑上「导入方案」即可还原设置、下载缺少的选股数据（含所需的财务、分红数据）并重新回测，回测后与方案记录的结果核对。策略用到的自定义因子连同代码一起保存；导入时显示代码，确认后才会保存和运行。回测页与选股页均可导入两种方案
- 新增：内置「股息率」因子（价值类）：最近一年的每股现金分红（年报与中期分红合计，送股、转增已折算）除以不复权收盘价，需先下载分红数据
- 改进：自定义因子编辑器与速查说明列出分红字段（div_cash、div_bonus、div_reserve）和股票的不复权收盘价 raw_close；用到分红字段的因子只适用于股票，选股、模拟盘与导出脚本会自动下载所需的分红数据
- 改进：选择标的与数据库预览的下拉框中，不复权、前复权的在线数据标出复权方式，同一代码的多份数据可以区分
- 修复：组合回测或分别回测同时选择同一代码的两份数据时，只回测了其中一份；现在两份分别计算，名称后标出复权方式
- 修复：选股数据「下载 / 更新」时指数行情按本次区间整体覆盖，下载较短区间后更早的交易日被删除；现在与已有数据合并

### Changes
- New: multi-factor selection plan files: save the universe, factors and weights, selection rules, period and costs (optionally with the backtest result) from the Export menu of the selection backtest, then use Import plan on another computer to restore the settings, download any missing selection data (including the financial or dividend data needed), rerun the backtest and verify the result against the one recorded in the plan. Custom factors used by the strategy are saved with their code; on import the code is shown and is saved and run only after confirmation. Both kinds of plans can be imported on the Backtest and Selection pages
- New: built-in Dividend yield factor (Value): cash dividends per share over the last year (annual plus interim, adjusted for bonus and capitalization shares) divided by the unadjusted close; requires dividend data
- Improved: the custom factor editor and cheat sheet list the dividend fields (div_cash, div_bonus, div_reserve) and the unadjusted stock close raw_close; factors using dividend fields apply to stocks only, and selection, paper trading and exported scripts download the dividend data they need
- Improved: unadjusted and forward-adjusted online data are labeled with their adjustment in the asset selector and the database preview, so several datasets of the same code can be told apart
- Fixed: portfolio or separate backtests that included two datasets of the same code ran only one of them; both are now computed, with the adjustment shown after the name
- Fixed: updating selection data overwrote the index prices with the requested period, so a shorter download removed earlier trading days; new data is now merged with what is already there

## 0.2.4（2026-10-07）

### 更新内容
- 新增：回测页选择多个标的时，可选择「分别回测」：同一策略在每个标的上单独回测，报告给出跑赢买入持有的比例、收益中位数、最差 10% 标的的收益与回撤对比，附策略收益对买入持有收益的散点图和逐个标的的明细（可下载 CSV、可打开任一标的的完整回测）
- 新增：择时回测模拟涨跌停与停牌（日线，默认开启，可在「资金与交易成本」中关闭）：开盘即跌停或停牌时卖出委托顺延至下一交易日开盘，开盘即涨停或停牌时买入委托作废，规则与多因子选股相同；可信度检查会提示受影响的委托次数。导出的 Python 脚本使用相同规则。此前开设的模拟账户保持原有规则
- 新增：回测方案文件（.sqplan）：在回测页「导出」菜单保存策略、标的、区间与费率（可附带回测结果），在另一台电脑的回测页「导入方案」即可还原设置、下载缺少的数据并重新回测，回测后与方案记录的结果核对。方案文件只含设置，不含行情与代码，代码策略请通过导出 Python 脚本分享
- 改进：程序内的更新说明不再显示发布页开头的「下载」一节

### Changes
- New: when several assets are selected on the Backtest page, they can be backtested separately: the same strategy runs on each asset on its own, and the report shows the share of assets beating buy-and-hold, the median return, the bottom-decile return and a drawdown comparison, with a scatter plot of strategy versus buy-and-hold returns and a per-asset table (downloadable as CSV; any asset can be opened as a full backtest)
- New: timing backtests now simulate price limits and suspensions (daily bars, on by default, can be turned off under Capital & trading costs): a sell order is carried over to the next open when the asset opens limit-down or is suspended, and a buy order is canceled when it opens limit-up or is suspended, following the same rules as factor selection; the credibility assessment reports how many orders were affected. Exported Python scripts use the same rules. Paper accounts opened earlier keep their original rules
- New: backtest plan files (.sqplan): save the strategy, assets, period and costs (optionally with the backtest result) from the Export menu on the Backtest page, then use Import plan on another computer to restore the settings, download any missing data, rerun the backtest and verify the result against the one recorded in the plan. Plan files contain settings only, with no market data or code; share code strategies as exported Python scripts
- Improved: the in-app release notes no longer show the "Download" section at the top of the release page

## 0.2.3（2026-10-06）

### 更新内容
- 修复：参数优化页的滚动优化完成后，结果区域（资产曲线、参数变化图、各窗口表格）整块不显示
- 修复：导出的 Python 脚本中残留一处包内相对导入（`from ..stocks.dividends import tax_rate`），改为在脚本中附带该函数源码，脚本可独立运行

### Changes
- Fixed: after a walk-forward optimization on the Optimize page, the whole results area (equity curve, parameter chart and window table) was not displayed
- Fixed: exported Python scripts contained a leftover package-relative import (`from ..stocks.dividends import tax_rate`); the function's source is now included so the script runs on its own

## 0.2.2（2026-10-04）

### 更新内容
- 组合模拟账户：在「资产配置」页完成组合回测后，可按当前权重与再平衡方式开设模拟账户。账户每个交易日与其他模拟账户一同推进，各成分（现金类、ETF 买入持有、择时策略、选股策略）按与回测相同的方式计算，到再平衡时点给出下一交易日开盘的调整交易；模拟盘页显示各成分的目标与当前权重、对应持仓、资产曲线（与各成分等权配置对比）及再平衡记录
- 资产配置流程的步骤条增加第 3 步「模拟盘」

### Changes
- Portfolio paper accounts: after a portfolio backtest on the Asset allocation page, open a paper account with its current weights and rebalancing rule. The account advances with the other paper accounts every trading day; each component (cash, buy-and-hold ETFs, timing and selection strategies) is computed exactly as in the backtest, and rebalancing trades are listed for the next open when due. The Paper trading page shows target and actual component weights, underlying holdings, the equity curve (against an equal-weight mix of the components) and the rebalancing history
- The Allocation workflow's step bar gains a third step, Paper trading

## 0.2.1（2026-10-04）

### 更新内容
- 从源码运行：依赖按经过测试的版本安装（`constraints.txt`，Python 3.12 及以上适用），依赖文件更新后，启动脚本自动重新安装
- 从源码运行：LiteLLM 改为可选依赖（`pip install litellm -c constraints.txt`）。此前它与 mootdx 的依赖版本冲突，可能导致首次安装失败
- AKShare 数据源：东方财富无法连接时，股票日线也自动改用新浪财经（等比复权，与 BaoStock 一致；此前只有 ETF 有备用接口）；东方财富失败后 15 分钟内直接使用新浪，无需每次等待重试
- AKShare 数据源：指数日线改为新浪财经优先、中证指数官网备用（东方财富指数接口经常无法获取数据）
- 新浪财经访问统一限速，被限制访问（HTTP 456）时立即暂停访问，不再反复重试；各接口均失败时分别列出原因
- 顶部「AI 模型」入口更名为「设置」，页面分为「AI 模型」与「关于 SimpleQuant」两部分；「关于」中新增项目主页、问题反馈、更新记录链接

### Changes
- Running from source: dependencies are installed at tested versions (`constraints.txt`, Python 3.12 and later); the start scripts reinstall them when the dependency files change
- Running from source: LiteLLM is now optional (`pip install litellm -c constraints.txt`); its dependency conflict with mootdx could make the first install fail
- AKShare source: stock daily bars now also fall back to Sina Finance when Eastmoney is unreachable (proportional adjustment, matching BaoStock; previously only ETFs had a fallback); after an Eastmoney failure, Sina is used directly for 15 minutes instead of retrying each time
- AKShare source: index daily bars now come from Sina Finance first, with the CSI website as a fallback (Eastmoney's index interface often failed)
- Requests to Sina Finance share one rate limit; when Sina restricts access (HTTP 456), requests pause immediately instead of retrying, and when every interface fails each reason is listed
- The "AI model" link at the top is renamed "Settings"; the page has an AI model section and an About section, which now links to the project page, issue tracker and changelog

## 0.2.0（2026-10-03）

### 更新内容
- 自然语言选股新增「在当前方案基础上修改」：例如「加入低波动因子，持股改为 30 只」，只调整提到的部分，其余设置保持不变
- 选股回测结果新增「AI 解读结果」
- AI 解读更客观：先与无风险收益比较绝对收益，参照夏普、卡玛比率的常用区间评价，基准下跌时说明超额收益的来源

### Changes
- Plain-language stock selection can now modify the current settings (e.g. "add a low-volatility factor, hold 30 stocks"); only the parts you mention change
- "Explain with AI" for stock-selection backtest results
- More candid AI explanations: absolute return vs. the risk-free rate, standard Sharpe / Calmar yardsticks, and how much excess return comes from a falling benchmark

## 0.1.4（2026-10-03）

### 更新内容
- **新增「资产配置」**（报头第三条流程）：
  - 参照证券公司适当性管理问卷进行风险测评，评定 C1 保守型 ~ C5 进取型及可承受的最大回撤；
  - 在现金、国债 ETF、宽基 ETF、黄金 ETF 及自定义的择时 / 选股策略之间给出参考配置（大类比例 + 风险平价，并按可承受回撤自动调整）；
  - 组合回测支持按月、季、年或偏离阈值再平衡，展示收益贡献、风险贡献与相关系数，权重可手动调整后重新回测
- **回测可信度检查**：回测、选股回测与参数优化的结果页自动提示交易次数不足、收益集中于少数交易、重抽样收益区间、参数优化组数过多及样本外表现明显下降等问题
- **模拟盘异常提示**：首页提示尚未设置每日自动运行、上次运行失败或数据多日未更新，模拟盘页显示失败原因

### Changes
- **New Asset allocation workflow**: a risk assessment modelled on broker suitability questionnaires (C1 conservative to C5 aggressive, with a maximum tolerable drawdown); a reference allocation across cash, Treasury ETFs, broad-market ETFs, a gold ETF and your own timing or selection strategies (class mix plus risk parity, adjusted to the drawdown limit); portfolio backtests with monthly, quarterly, yearly or threshold rebalancing, return and risk contributions, correlations and editable weights
- **Backtest credibility assessment**: backtest, stock-selection and optimization results now flag too few trades, returns concentrated in a few trades, the bootstrap range of returns, large numbers of parameter combinations tested and markedly weaker out-of-sample performance
- **Paper-trading alerts**: the home page reports a missing daily schedule, a failed last run or data that has not been updated for several days; the paper-trading page shows the cause of a failure

## 0.1.3（2026-10-03）

### 更新内容
- **新增 macOS 版与 Linux 版**（Apple 芯片 / Intel 芯片的 dmg，Linux x86_64 的 tar.gz），同样支持自动更新
- 模拟盘「每日自动运行」在 macOS / Linux 上分别使用 launchd、systemd 用户定时器（或 crontab）
- 修复：安装版进入模拟盘页、设置定时任务时会闪一下命令行窗口

### Changes
- **New macOS and Linux builds** (dmg for Apple silicon / Intel, tar.gz for Linux x86_64), with automatic updates
- The paper-trading daily schedule uses launchd on macOS and a systemd user timer (or crontab) on Linux
- Fix: the installed app briefly flashed a console window on the paper-trading page and when scheduling the daily run

## 0.1.2（2026-10-02）

### 更新内容
- **可转债多因子选股**：选股页股票池新增「可转债（全市场）」，含已退市转债（2017 年起），避免幸存者偏差
  - 因子：双低、转债价格、转股溢价率、纯债溢价率、转股价值、发行规模、剩余期限、正股涨幅与波动率等
  - 选股条件：价格上限、日均成交额、剩余期限、转股溢价率上限
  - 回测规则：每手 10 张、T+0；2022-08-01 起涨跌幅 ±20%（上市首日 +57.3% / −43.3%）；付息按税后利息计入；强赎或到期赎回公告后的下一个交易日卖出
  - 支持因子研究、选股回测、滚动优化、模拟盘、导出独立 Python 脚本和自然语言选股
- **利率与信用利差**：数据页可下载中债收益率曲线；规则条件新增 10 年期国债收益率、期限利差、信用利差，可用于择时
- **债券 ETF**：T+1 改为按品种执行，债券 / 货币 / 黄金 / 跨境 ETF 及可转债按 T+0 处理；新增「定比再平衡」模板（如股债 60/40）；常用标的增加国债、十年国债、短融、可转债 ETF
- 修正：沪市 111 开头的可转债被识别为深市

### Changes
- **Convertible-bond multi-factor selection**: new "Convertible bonds (all)" universe including delisted bonds since 2017 (no survivorship bias)
  - Factors: double-low, price, conversion premium, premium over bond floor, conversion value, issue size, years to maturity, underlying-stock return and volatility
  - Filters: max price, average turnover, years to maturity, max conversion premium
  - Rules: lots of 10, T+0; ±20% price limits from 2022-08-01 (+57.3% / −43.3% on the first day); after-tax coupons; holdings sold the day after a call or maturity notice
  - Works with factor research, backtests, walk-forward, paper trading, standalone Python export and natural-language selection
- **Rates and credit spreads**: download ChinaBond yield curves on the Data page; rule conditions now include the 10-year yield, term spread and credit spread for market timing
- **Bond ETFs**: T+1 now applies by product type (bond, money-market, gold and cross-border ETFs and convertibles are T+0); new "Fixed-weight rebalancing" template (e.g. 60/40 stocks/bonds)
- Fix: Shanghai convertibles with codes starting 111 were treated as Shenzhen

## 0.1.1（2026-10-01）

### 更新内容
- 新增自动更新：启动时检查新版本，仅下载有变化的文件；更新文件经数字签名校验
- 设置页新增"关于"区域，可查看当前版本、手动检查更新，并可关闭启动时自动检查
- 更新失败时保留原版本，并提示原因
- 0.1.0 用户需手动下载本版安装包覆盖安装一次，此后即可自动更新

### Changes
- Automatic updates: checks for new versions at startup and downloads only the changed files; update files are verified by a digital signature
- New "About" section in Settings: view the current version, check for updates manually, or turn off the startup check
- If an update fails, the previous version is kept and the reason is shown
- 0.1.0 users need to install this version manually once; later versions update automatically

## 0.1.0（2026-10-01）

### 更新内容
- 首个公开版本（Windows）
- 数据：AKShare、BaoStock、通达信本地数据，CSV 导入
- 策略：模板、条件组件、自然语言描述（AI）、Python 代码
- 回测：A 股交易规则（整手、T+1、印花税、最低佣金），分红再投资或现金分红并扣红利税
- 参数优化：网格搜索热力图、样本外检验、滚动优化（Walk-forward）
- 多因子选股：沪深300 / 中证500 历史成分股，因子研究、中性化、IC 加权
- 本地模拟盘：与回测相同的代码逐日推进，可定时自动运行
- 导出：独立 Python 脚本，聚宽 / 掘金 / QMT 策略文件

### Changes
- First public release (Windows): data import, strategies, A-share backtesting, parameter optimization, multi-factor stock selection, local paper trading and export
