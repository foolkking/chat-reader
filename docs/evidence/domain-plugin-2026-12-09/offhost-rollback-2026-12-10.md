# v0.1.41 发布与 v0.1.35 异机保全

保全检查点：**2026-12-10 03:46:55 UTC / 11:46:55 北京时间**；
后续准入检查点为 **04:45 UTC / 12:45 北京时间**，见[公网阻塞](#gateway-blocker)；
**04:54 UTC / 12:54 北京时间**已补[父区委派追踪与结论更正](#dns-correction)；
**05:14 UTC / 13:14 北京时间**确认[部署机递归DNS不一致是当前阻塞](#dns-resolution-blocker)；
**05:22 UTC / 13:22 北京时间**核对Docker容器沿用相同上游DNS。此页不是部署成功回执。
生产仍是 v0.1.36 / `375b6e5528679a30778321e3b3d8fad28690f653` / `20261208_0071`。
配套[脱敏机器回执](offhost-rollback-2026-12-10.json)包含原证据摘要、操作时间和边界。

## 已发布，不重复发布

v0.1.41 的精确应用提交为 `9182f32ce036ce16a4d4849101d6638e7b0b448d`。
本节依据已保存、独立核验的精确运行证据，不冒充本次实时 Actions 查询。

| 门槛 | 精确运行/尝试 | 记录结果 |
|---|---|---|
| 分支资格 | `48345841223/1` | 19/19，24制品及四片原生 API 证据核验 |
| 标签资格 | `48356154742/1` | 19/19 |
| 签名发布 | `48356095702/1` | 11/11；七项双域场景、原演练及30个程序时序样本 |

Release ID `475615338`。独立检查已核验原信任根、清单/工具包签名、角色镜像及 registry digest。
镜像包 SHA-256 `527dfd993b87a736bcf277d8aafe782ff7ae0d74d4dcddd4d7ce8877d8ba2814`；
工具包 SHA-256 `3ae97bf07884926a9b1ddd53e727a66af6ce6589007006716bcccda53f403d4c`。
不得移动标签，不用 v0.1.40 的失败发布或局部测试替代本次资格。

## 为什么迁出，迁出了什么

用户明确不能扩容，允许检查可清理对象或把备份移到 E 盘。只读调查发现 DNF 缓存约228 MiB，
不足以补足当时约626 MiB缺口；Docker标记可回收的旧镜像恰是需保留的配套程序。
两个 swap 均在用，build cache 为零。未清 DNF、journal、swap、镜像或业务卷。

旧 E 盘临时目录被用户确认清理后，没有沿用其已不存在的密文或恢复证明。
从仍完好的服务器 v0.1.35 停写备份重新复制八文件，AES-256-GCM分段加密并独立读回；
同时验签并读回 v0.1.35 所有应用角色与精确 PostgreSQL 程序。
新长期位置为 `E:/chat-reader-backups/king/v0.1.35-before-v0.1.36-20261208`。

**恢复依赖：** 密钥由当前 Windows 用户 DPAPI 保护，必须保留该用户配置；E 盘文件本身
不是任意电脑可直接解密的便携备份。服务器不再保有这份数据副本，灾难恢复需要本机在线、
解密、回传及隔离恢复；不承诺即时恢复。它是0070升级前状态，不是现役0071数据的最新副本。
不能仅切旧镜像或让旧 worker 接管现库。服务器配置、密钥及登记另有保全边界，本集不是全机备份。

## 实际恢复及独立读回

03:32:15–03:40:48 UTC（11:32:15–11:40:48 北京时间），恢复命令 exit 0。
使用原 PostgreSQL 镜像、独立 PID/IPC/mount/network namespace、禁交换 cgroup及加密临时盘；
没有生产数据库连接、用户任务重放或生产数据写入。

| 检查 | 实际结果 |
|---|---|
| 数据库 | schema `20261207_0070`；97表、160个有效外键、0无效外键 |
| assets | 5,944文件；独立读回2,394,934,720字节 |
| imports | 2,443文件；独立读回2,697,276,824字节 |
| offline | 64文件；独立读回1,304,580,876字节 |
| exports | 0文件、216目录 |

四卷合计8,451文件。原清单 SHA-256：
`1feba84a3aac69411ab03f317ba09ab54a53f76c41853e116c95773319958d46`。
实际恢复回执 SHA-256：
`5ef62c33d4775f5746ad908d91533c4579d1fc5d4863c281025f054d5cb6ab45`。

03:44:00 UTC再次对全部八份密文解密读回后，守卫脚本获取适配器锁、校验精确状态、
服务/镜像/文件身份和所有原件摘要；先持久保存 root 私有异机定位回执，再逐文件移除原备份。
03:44:54 UTC exit 0；只移除八个明确文件及其空叶目录，不递归清理其他路径。
这只是移除重复副本，**并未退役唯一恢复集**；v0.1.35和现役配套镜像都保留。

| 容量 | 实测字节 |
|---|---:|
| 移除前可用 | 9,738,588,160 |
| 移除后可用 | 15,626,190,848 |
| 增量 | 5,887,602,688（约5.48 GiB） |

03:46:54 UTC独立SSH读回确认服务器定位回执为root私有、原数据目录已不存在，回执摘要匹配。
前后四角色身份、镜像、挂载、配置、宿主工具和五个无关服务保持一致；worker心跳新鲜。
两域经本机回环SNI/TLS校验：登录/健康200且构建匹配、匿名管理401、无票据监控404。
这不是公网外部网络或真实管理员登录验收。

## 新鲜容量预估及接下来门槛

03:45:32 UTC，对上述精确签名发布及新鲜现场重跑只读预算，exit 0：
stage余量 **5,107,759 KiB（约4.87 GiB）**；restart净装载/增长余量5,458,476 KiB。
DNF缓存未动。它仍是**签名绑定的预估**，不是实际updater准入或部署。
新升级前备份依然在服务器按原门槛预算，未拿E盘空间抵扣。

在03:46 UTC保全检查点，按[双域运维合同](../../system/ONLINE_UPDATES.md#registered-ingress)待执行：同版签名工具包、
精确旧检查缓存归档、网关审计接纳、分别领取准备/切换票据、完整维护与新版本健康、
新冻结v0.1.36数据加配套镜像实际恢复。票据必须来自真实近期认证的根管理员；
不得提取密码/Cookie、带外造票据或提前停止协调器等待用户。该时点这些步骤尚未执行；后续实际进展如下。

<a id="gateway-blocker"></a>
## 04:45 UTC：工具与归档完成，公网审计拒绝，未部署

[本轮脱敏机器回执](gateway-admission-2026-12-10.json)只汇总指定原证据及其摘要，
不包含原始state、浏览器Cookie、账号或对话数据。临时原证据位于
`E:/chat-reader-temp/reader-resume-single-20261210/continue-1220`。

| UTC / 北京时间 | 实际动作与边界 |
|---|---|
| 04:29 / 12:29 | E盘八份密文再次完整认证解密读回，无远端复制；不冒充再次实际恢复。 |
| 04:32 / 12:32 | 根管理员真实同源会话领取准备监控票据后，停止协调器、保持业务及进度服务在线。签名kit只更新`updater`、`host.py`、新增`gateway_config.py`；旧工具保留，无Compose/.env/Nginx覆盖。 |
| 04:33 / 12:33 | `archive-current-candidate` exit 0；仅清除与现役完全相同且已获精确批准的Candidate，原state字节和完成回执保留。 |
| 04:33、04:34 / 12:33、12:34 | 两次`audit-configuration`均exit 1；第二次仅取得安全拒绝位置`host.py:897`。未执行accept、authorize、prepare或apply。 |
| 04:36 / 12:36 | 恢复协调器；独立进度在线，无维护标记。 |
| 04:41、04:45 / 12:41、12:45 | 有界、只读DNS及正常公网HTTPS复核；服务器当次混合返回Cloudflare 403/1010与源站200。04:45仍为原版本，双域未接纳、无Prepared。 |

归档前state SHA-256为`8cd4e33a44d7fb1c451c571c330a347c4d40a9353a51d00cf0cc67df23338f2a`；
归档后及04:45读回均为`73168e0572fd620c139c0199ef48a401e82281d0faee688283fc7c696e11f1c1`。
现役镜像、数据库及业务配置没有因安装宿主工具而升级。

**已证实：** 适配器以原域名、正常TLS、无代理、无重定向的urllib请求检查两域。
`gateway_op → health → probe`在公网健康检查处拒绝。当时从递归答案选出的两台Cloudflare NS均以AA标记返回代理地址，
但没有查父区委派，这不证明它们是当前被委派的权威（04:54已更正，见下文）；
04:41两递归解析器的A答案不同，04:45直接查询两者已同为代理地址，但六次系统解析/HTTPS仍有两次源站200、
四次Cloudflare403（`error code: 1010`、无构建标识）。回环SNI/TLS200不能代替公网验证。

**04:45未证实：** Cloudflare中实际命中的规则/安全功能、递归解析路径不一致的具体原因尚未确定；
没有控制台事件证据，不能仅凭1010认定某个开关。未改DNS、CDN、解析器、hosts、UA或TLS校验。
完整切换还需双域拒写及重新开放校验，因此不能重试到偶然200就继续维护。

<a id="dns-correction"></a>
### 04:54 UTC更正：父区实际委派Hola，递归答案不一致

[DNS委派更正回执](dns-delegation-correction-2026-12-10.json)记录这次只读链路及原证据摘要。
用户随后确认准确域名对为**`chat.king.2bd.net`与`foolkkk.cv`**；此前提及的`fool.cx`是误写，未作为部署目标。
服务器私有批准材料中的别名与用户确认一致；未因此更换批准材料或网关。

从两台根服务器查询`.cv`，再向其返回的`anyc.dnsnode.net`与`c.dns.pt`分别查询，
两台父区均将`foolkkk.cv`委派至`ns1.hola.cv / ns2.hola.cv`（TTL86400）。
随后直接查询这两台受委派服务器，均以AA标记返回同样的NS和A `47.251.100.201`（TTL300），
SOA serial均为2422323300；这与Windows本机查询相符。

同一批服务器侧查询：`100.100.2.136`返回Hola NS与源站A，`100.100.2.138`仍返回
`yadiel.ns.cloudflare.com / zita.ns.cloudflare.com`及Cloudflare A；这些递归答案TTL均为10。
因此目前已证实的是**递归答案与当前父区/权威不一致**，不是必须修改Cloudflare防护。
旧权威可以继续回答AA，不能以此替代父区委派证据。未凭IP所属网络推断用户在使用CDN代理。

缓存、转发链或委派传播中何者导致差异仍待查；没有更改解析器、清缓存、写hosts、改UA、
关闭TLS校验、修改DNS/CDN、重启服务或重跑部署准入。原403请求与失败回执仍有效且完整保留。
本轮只读脚本为临时目录`domain-clarification/delegation-readonly.remote.py`，通过SSH标准输入运行；
DNS查询exit 0代表诊断完成，不是升级门槛通过。DNS查询未执行DNSSEC密码学校验。

<a id="dns-resolution-blocker"></a>
### 05:14 UTC：准确域名已确认；生产机递归DNS造成网关探测不稳定

[服务器DNS、HTTPS和容器转发对照回执](dns-resolution-2026-12-10.json)固化本节精确输入及摘要，
不含登录Cookie、DNS票据、个人账号或原始更新器状态。

**配置及可观察事实：**

- 用户确认主域`chat.king.2bd.net`、别名`foolkkk.cv`。服务器已登记主域及本地批准材料中的别名与之相符。
- 生产机`/etc/resolv.conf`由NetworkManager生成，仅列`100.100.2.136`、`100.100.2.138`；`resolvectl`不可用。只读`nmcli`确认这两个地址配置在`eth0`，没有改动连接。
- 直接向父区和当前Hola授权服务器查询，以及从生产机直接询问公共递归`1.1.1.1`、`8.8.8.8`，都得到NS `ns1.hola.cv / ns2.hola.cv`、A `47.251.100.201`。后两者是**递归查询目标**，不是要替换域名的授权NS。
- 相反，生产机两个已配置递归器在多次采样中交错返回旧/不一致的NS和A：一会儿Hola NS、一会儿Cloudflare NS；别名A有时为源站、有时为`104.21.95.147 / 172.67.145.128`及IPv6 Cloudflare地址。回答TTL为10秒。主域各递归答案稳定为源站A。
- 05:14 UTC无代理、无跳转、正常TLS验证的HTTPS GET `/api/health` 共6次：主域3/3为源站200且有构建标识；别名2次为同一源站200，另1次因当前解析到旧Cloudflare地址而返回403且无构建标识。按系统正常解析，未固定IP或使用`--resolve`。
- 05:22 UTC只读`docker inspect/exec`：API、Web、import-worker均未配置专属DNS，容器经`127.0.0.11`内置解析器转发到主机的同一对`100.100.2.136/.138`；故此错误路径不只影响更新器。读取到的`nmcli`摘要命令有一字段不受支持并exit 2，未改配置；上游转发来源已由NetworkManager生成的`resolv.conf`及Docker `ExtServers`独立确认。
- 因而已定位403的直接路径：生产机的正常DNS解析有时选择旧Cloudflare地址，再在那里收到403/1010；目前证据不表明域名正委派给Cloudflare或需要改Cloudflare安全规则。父区追踪与这个递归器异常可同时为真。

外部递归查询虽已正确，但网关更新器按生产机正常系统解析做检查。禁止为通过门禁而固定hosts、指定源站IP、伪装UA、跳过TLS、换掉探测器或只靠偶然200继续；否则会掩盖实际解析差异。
生产机解析器来自云平台/NetworkManager，Docker应用容器沿用该上游。更改它可能影响同机全部容器、更新源和其它服务名；**尚未获准修改**。可选安全路径是请求主机服务商修复/刷新其两个递归地址，或由用户明确授权后评估主机级DNS切换及回滚/内部名称影响，再实施。只替换更新器进程解析而不处理容器会掩盖故障，不能作为绕过。两种路径都需先评估和复核，本轮未改。

保留一次早期HTTP包装脚本在记录403后读取`HTTPError`属性时触发的`AttributeError`，不作为门禁结果；后续修正脚本未读错误正文，完成上述6次状态/解析采样（exit 0）。旧的双域`audit-configuration`两次exit 1原样保留；clean HTTPS采样也不等于更新器审计通过。13:13 UTC远端只读状态仍是v0.1.36、协调器/进度active、无维护、未接纳/Prepared；真实浏览器准备票据当时有剩余期限，但这不是永久授权，切换另需近期认证的新票据。未停止服务、未写入应用或网络配置。

**截至05:14的当时建议（后续续接见5:41 UTC）：** 请授权一种处理方向：

1. 联系服务器/云平台服务商修复`100.100.2.136/.138`对该域的过期/矛盾解析；或
2. 授权我评估并修改**仅此生产主机**的NetworkManager DNS，先确认内部名称及容器影响、备份原连接DNS设置并制定能从SSH恢复的操作，再实际变更。

在取得服务商修复或主机DNS修改的明确授权前，继续只读观察，不暂停协调器；修复后还须稳定的双域正常公网探测和完整已签名更新流程。

**续接顺序：**

1. 按上述授权路径处理生产机递归DNS。撤回此前要求用户登录Cloudflare改防护的前提；保留现役服务，不为等待用户长期停协调器。
2. 修复后以正常公网路径核验两域稳定通过；重新核对运行态、任务、容量、签名及E盘恢复集，再按运维合同审计、接纳、准备和切换。
3. 安装及缓存归档已经完成，不能重放。`production-admission.py`与`operator-step.py pause`仍断言旧state，`bootstrap-v041.py`仍要求旧工具/输入未安装；应审查并适配已证实的归档后守卫，不恢复旧state或手填Candidate绕行。
4. 准备票据有时限，切换必须另外领取不同ID的新票据；不持久化Cookie或将旧票据当永久授权。旧作业`succeeded`属于上次v0.1.36部署，不是本次成功。
5. 新版健康与新冻结v0.1.36数据及配套镜像实际恢复通过前，保留E盘唯一已验证v0.1.35恢复集。

<a id="gateway-recheck-2026-12-10"></a>
### 05:41 UTC（13:41 北京时间）：按原流程再次审计，仍拒绝；协调器已恢复

[本次脱敏回执](gateway-continuation-2026-12-10.json)记录所有生产步骤的退出码、时间、脚本/收据摘要及最终状态。应用户要求，本次没有额外查询 DNS；没有更改解析、hosts、TLS或探测器。

| UTC / 北京时间 | 实际动作与结果 |
|---|---|
| 05:39 / 13:39 | 对照归档后已核验 state SHA `73168e0572fd620c139c0199ef48a401e82281d0faee688283fc7c696e11f1c1`，使用一次性本地操作副本；只将暂停守卫的预期 state 从已归档前摘要改为此精确归档后摘要，AST及逐字节差异核验通过。暂停协调器 exit 0，现役、进度和 state 均未变。 |
| 05:40 / 13:40 | 原 `audit-configuration` 正常门禁 exit 1，返回 `adapter refused gateway-audit at host.py:897`。保留失败；未接受网关，也未创建别名授权、准备或切换。 |
| 05:40 / 13:40 | 立即通过既有恢复步骤启动协调器，exit 0；之后独立只读复核（05:41:16 UTC）确认协调器和进度服务 active、无 maintenance、无网关接纳/准备，state SHA 仍相同，生产仍为 v0.1.36。 |

审计拒绝后不继续后续签名配置步骤，不以“假定DNS正常”代替实际门禁结果，也不重试到偶然通过。生产保持运行，当前停止在网关只读审计；唯一已验证的 E 盘回滚集及配套镜像未动。

本次续接收据及操作副本保存在 `E:/chat-reader-temp/reader-resume-single-20261210/continue-1337`；最终只读状态命令为 `python -B operator-step-postarchive.py status`，只用于此已归档状态的续接守卫。

可复现只读入口：在上述临时目录运行`python -B operator-step.py status`；
`dns-diagnostic.remote.py`通过`ssh -T king 'python3 -I -B -'`标准输入运行，只有有限DNS查询和匿名健康GET。
保留前两次审计失败、本次续接的第三次审计失败、早期DNS诊断的AttributeError及有效回执，不将失败标记为通过。

## 可复现入口与失败保留

本次临时证据根：`E:/chat-reader-temp/reader-resume-single-20261210/king-storage`。
命令均在进程内设置TEMP/TMP到此根，原日志/回执未覆盖：

- `python -B run-readonly.py inventory`、`drilldown`、`rollback-readback`、`runtime`：SSH只读扫描/核验。
- `python -B prepare-escrow.py`、`prepare-programs.py`：有身份/重复运行保护的保全工具，不应盲目重跑覆盖。
- 长期目录 `recover.py`：真实恢复入口；实际 WSL/unshare 命令与脚本摘要见机器回执。
- `python -B retire-duplicate.py check` / `remove`：仅本次原集合，成功后不可再次移除；守卫及源码摘要留档。
- `python -B production-admission.py v0.1.41 9182f32ce036ce16a4d4849101d6638e7b0b448d 48356154742 48356095702`：
  入口在 `E:/chat-reader-temp/domain-plugin-release-1209/candidate-archive-1209`，本次仅只读预算。

保留两次只读扫描失败（既有路径含换行，改为NUL分隔解析）、一次程序元数据失败
（按不可变ID保存的PG镜像 `RepoTags=null`，仅修正展示）、一次移除前干跑失败
（宿主Python3.6不支持 `fromisoformat`，改严格UTC解析，600秒新鲜度不变）。
未弱化签名、摘要、容量、恢复、状态或锁门槛。旧 v0.1.40 失败及历史跳过仍保留。
本任务5 GiB加密临时盘删除被工具策略在执行前拒绝，未改用其他删除方式；文件仍在临时证据根的
`restore-v35/v35-local-restore-03.xts`，长期保全集不受影响。

产品100项审查仍在进行，尚未交付完整列表/前50项；基线未部署前不实施产品代码优化。
桌面0.3.24已在此前读回，本轮未替换；浏览器重载与真实账号操作仍未代验。

<a id="update-auth-recovery-2026-12-10"></a>
## 07:55 UTC（15:55 北京时间）：网页更新认证拒绝与恢复流程诊断

[脱敏机器回执](update-auth-recovery-2026-12-10.json)。只读诊断，不是修复或部署验收。

- 截图提示为“请重新登录根管理员账户，再确认此操作。”现役 `375b6e5528679a30778321e3b3d8fad28690f653` 的更新面板将 `FRESH_LOGIN_REQUIRED` 映射为这段文案；API对 `/ticket` 和 `/prepare` 均校验根管理员及会话 `created_at` 距今0至600秒。不是普通登录会话失效的同义词，也不是最后活动时间。没有读取用户会话、密码或Cookie，因此未证明实际会话年龄；也没有网络回执区分两请求中哪一个被拒绝。
- 面板先领取票据再提交prepare；任一上述认证拒绝都在对应宿主操作之前。独立状态在15:02、15:19、15:55均无Prepared/维护，生产仍v0.1.36，末次作业ID及更新时间相同，旧 `apply/succeeded` 不是本次成功。15:55状态命令exit 0，无SSH stderr；本轮未运行prepare/apply，也未重新做HTTP健康或容器检查，不将协调器active泛化为全部业务验收通过。
- **已确认的界面缺口：** 报错后用 `!error` 隐藏下载操作；无直接重新验证入口、无本次尚未启动的明确反馈；“检查更新”不会刷新登录创建时间，“查看最近更新进度”也需要先通过同一近期认证门禁。`follow(id)` 位于操作请求的恢复catch之外；两阶段失败缺少统一恢复处理。已有 `/login?reauth=1` 能保留登录表单，但更新面板未接入返回更新上下文的流程。
- **修复方向（尚未实施）：** 保留600秒门禁，区分认证拒绝、明确未提交和结果未知；提供重新验证及安全返回，返回后重新读取版本/计划并由用户再次确认，不自动重放特权动作。用合成过期会话覆盖ticket与prepare两阶段、重复点击、旧进度和断网；本轮未运行这些新测试，不宣称视觉或完整交互验收。
- **候选边界：** v0.1.41的面板Git blob与现役相同，均为 `6642aba857ca6df22ce7dd3444c25a1061333f8c`；API差异仅为已登记来源匹配，600秒门禁未改。不能声称部署v0.1.41就会修复这次交互。本轮不改已签名候选。
- **部署另有未解条件：** state SHA从15:02的 `73168e0572fd620c139c0199ef48a401e82281d0faee688283fc7c696e11f1c1` 变为15:19及15:55的 `909e56942f70b78df7b8a87ddc28263e9d3f9538f3019b3e0af1b90c06220a6f`。尚未取得字段差异，不能归因于这次点击。现有pause副本仍严格绑定前者，禁止只换预期摘要来继续；归档已完成不能重放。普通面板生成随机作业ID并调用prepare，而本次双域流程需要另行绑定指定prepare/apply ID与配置批准，重新登录不替代这些前置条件。

状态命令在 `E:/chat-reader-temp/reader-resume-single-20261210/continue-1337` 运行 `python -B operator-step-postarchive.py status`，进程TEMP/TMP同目录。最终原始回执 `operator-status-1796889345425910900.json` SHA-256为 `99cde998fcb64231b5b96b06d3983ec432fe64907700522d66e42738e61d8805`；远端状态时间 `2026-12-10T07:55:51.717613Z`。本轮未查询或改动DNS/hosts/NetworkManager，未操作生产数据或回滚集。既有网关审计失败保留，与本次认证拒绝分开记录。

<a id="update-candidate-recheck-2026-12-10"></a>
### 08:31:51 UTC（16:31:51北京时间）补充：Candidate差异已核对，未执行修复

通过现有SSH身份只读比较root私有state及原归档，在远端仅输出白名单版本/源码SHA、摘要和相等性，不输出完整state。封存的原始字节SHA为 `8cd4e33a44d7fb1c451c571c330a347c4d40a9353a51d00cf0cc67df23338f2a`；其 `.done` 值等于15:02状态摘要 `73168e…11f1c1`。当前state仍为 `909e56…220a6f`，读取前后字节稳定。

相对该封存原态，`Current/Fingerprint/Job/LastFullMS/Prepared/Previous/Used` 均结构相等，只有Candidate不同；原Candidate等于现役，当前为 `v0.1.41 / 9182f32ce036ce16a4d4849101d6638e7b0b448d`。这定位了变化内容，**未识别具体写入者或请求**。`engine.go` 的正常check会保存候选，不能据此断言就是此次截图中的按钮写入。

`configuration.go:400`的网关登记拒绝非空Candidate；`candidate_archive.go:27`的归档投影明确只接受与现役完整相等的Candidate，不能用于这一真正新版。因此近期登录只解除认证拒绝，并不能解决此次配置迁移的候选接续冲突。未清候选、未改state、未重放归档、未变更批准或放宽守卫；部署仍未完成。前段“未取得字段差异”是15:55历史，已由本次补充推进。

<a id="update-auth-no-reauth-local-fix-2026-12-10"></a>
## 2026-12-10 19:28（北京时间）：移除更新流程的10分钟重新登录要求（本地候选，未部署）

[脱敏实现与验证回执](update-auth-no-reauth-2026-12-10.json)。此次从 `v0.1.41 / 9182f32ce036ce16a4d4849101d6638e7b0b448d` 发布工作树继续，未改主工作区或已签名标签。

- API `/ticket`、`/prepare`、`/apply` 与 `/rollback` 均不再用会话创建时间做600秒检查。`require_root_admin`、写请求同源校验、prepare/apply前审计、短时更新票据仍在；未放宽签名、状态、备份或宿主准入。
- 面板把领票和更新动作纳入同一错误恢复块，刷新状态失败不会覆盖原始错误。旧服务器仍返回 `FRESH_LOGIN_REQUIRED` 时，不再叫用户重登，而是说明当前服务器版本旧、更新操作没有启动，先部署修复；不会自动重放操作。
- 首轮更新API专项 **13 passed**：专门把根管理员session创建时间改成11分钟前，仍成功领取ticket并调用prepare；普通用户ticket/prepare仍403/404拒绝；空/外部Origin均403且host updater未收到请求。`corepack pnpm run typecheck` 与 `corepack pnpm run lint` exit 0。20:18北京时间的扩展复验见本节末尾。
- 完整API套件未完成。首次专项中的4个新增断言因预期错误码错置失败：全局中间件在路由前统一返回“Cross-origin request denied.”，不是 `ORIGIN_DENIED`；保留失败日志，仅移除错误码断言，403和“updater未被调用”仍是门禁，之后13项通过。全量尝试的pnpm参数转发也曾exit 4/0 tests；修复参数后低输出全量运行在约1%处记录一个失败标记、进度约2%时中断，未得到失败用例详情，故不声称其与本补丁有关或无关。`-x -vv`复跑通过整个 `test_admin_updates.py` 模块，仍在完整套件结束前中断。
- 19:28:31北京时间updater只读状态exit 0、SSH stderr 0：生产v0.1.36、revision `375b6e5528679a30778321e3b3d8fad28690f653`；协调器/进度active、maintenance/prepared/gateway pending/gateway accepted均false。state摘要与16:31复核相同。该探针没有读取公网HTTP健康，不涉及DNS。没有部署、修改生产state、签名发行或触碰唯一E盘恢复集。
- 由于现役v0.1.36仍跑旧API，新代码尚未提交、无对应精确CI或签名包，线上截图问题当前仍未修好。没有采用伪造身份、手工容器替换、直接改state或绕过签名。双域迁移的真实Candidate和配置网关拒绝条件仍需单独按批准合同解决；普通下载/准备不等同于迁移。

**20:43北京时间追加复验：** 最终 `tests/test_admin_updates.py` 18项通过（`20:42:39.5290094–20:43:23.1127500 +08:00`）；合并 `test_admin_updates.py`、`test_program_update_confirmation.py`、`test_auth_web_origins.py` 的回归共46项通过（开始 `2026-12-10T20:41:02.2916571+08:00`，结束 `20:42:01.0081161+08:00`，exit 0）。11分钟前的有效根管理员会话可以先取短时ticket，再分别请求prepare/apply/rollback；审计仍记录操作，普通用户与缺失/外部Origin仍无法触发宿主调用。原始日志及源码摘要见 `E:/chat-reader-temp/reader-resume-single-20261210/continue-1337/api-flow-final-13/`；最终更新路由日志见 `E:/chat-reader-temp/reader-resume-single-20261210/continue-1337/update-module-final-14/`。Web typecheck/lint此前于18:59:53 +08:00 exit 0；Ruff在显式忽略基线fixture重名F811后exit 0，未改该夹具导入。随后将**真实 `VersionUpdatePanel` 组件**挂到合成Chrome页面：375px完成 `/ticket → /prepare → ticket → /apply`、校验prepare/apply使用不同ID且绑定准备receipt、显式确认后跳转进度；ticket或prepare分别返回旧 `FRESH_LOGIN_REQUIRED` 时，在375px/1440px均显示旧服务器/无需重登，停止后续特权请求，无横向溢出或浏览器错误。5个合成浏览器场景通过；mock transport不代表线上API/实际下载。截图、脚本和输出位于 `E:/chat-reader-temp/reader-resume-single-20261210/continue-1337/ui-flow-12/`。Go updater测试没有运行（本机找不到Go executable）；没有真实下载/预装、签名发布或生产切换。整套API的失败标记仍未分类、运行被中断，详见前述记录。生产仅以19:28:31只读探针为证；本地修复不含在现役v0.1.36或已签名v0.1.41中。

**21:10北京时间全量复跑边界：** 在同一精确工作树 `9182f32ce036ce16a4d4849101d6638e7b0b448d` 再启动 `python -m pytest -x -vv --tb=short -p no:cacheprovider --basetemp <task-temp>`（`apps/api`，收集7,880项）。日志创建于 `21:04:27.5175511`、最后写入 `21:10:50.2798780 +08:00`；整个 `test_admin_updates.py` 模块通过，未观察到失败，随后到约2%时主动发出 Ctrl-C 控制运行时间。退出码1对应人为中断，不是测试失败或整套通过。日志及中断分类回执留在 `E:/chat-reader-temp/reader-resume-single-20261210/continue-1337/api-suite-diagnosis-16/`。此前 quiet 全量运行的单个 `F` 仍无测试详情，保持未分类；本次未复现它，不能据此归因或排除。



**20:35北京时间只读生产UI观察：** 在已打开的内置浏览器中读取“运行状态→版本更新”，页面显示网页/API revision `375b6e552867`、API `0.12.0`、当前`v0.1.36`、可用`v0.1.41`，并仍显示旧提示“请重新登录根管理员账户，再确认此操作”。可见“检查更新”和“查看最近更新进度”；没有点击它们，也没有提交ticket/prepare/apply。该观察证明旧UI在生产仍在线，但不区分先前截图的错误究竟来自ticket还是prepare。截图/请求未保存凭据、Cookie或状态原文。**

本地临时原始日志及退出码位于 `E:/chat-reader-temp/reader-resume-single-20261210/continue-1337` 对应任务子目录；首轮失败、被中断的全量记录均保留，未覆盖。回执只保留更新器状态摘要及作业阶段，不包含作业ID、用户Cookie、凭据或state原文。

<a id="candidate-migration-local-2026-12-10"></a>
## 2026-12-10 22:49（北京时间）：真实新版 Candidate 归档候选，本地测试通过，未发布/未部署

[脱敏机器回执](candidate-migration-2026-12-10.json)。在只读确认的分支 `codex/reader-domain-download-1209`、基线 `9182f32ce036ce16a4d4849101d6638e7b0b448d` 继续编辑；既有认证/API/UI改动及其它证据未清理、未暂存。新增 updater CLI `archive-approved-candidate` 是分离操作，未扩宽 `archive-current-candidate` 的“Candidate 必须与 Current 完全相同”合同。

- 新路径只允许归档更高版本、签名发行有效、来源兼容且同 schema/ABI 的非混装 Candidate；拒绝 Prepared、活动/恢复任务、网关记录、maintenance 和任何不精确前后态。批准必须同时匹配精确原state字节摘要、现役原始签名清单摘要、候选签名清单摘要、可选 transition 原始字节摘要、state中的Asset ID及24小时内期限。固定 root 私有文件名和 Ed25519 验签；不做 HTTP、feed 或宿主adapter调用。
- state 更新仅替换原始JSON的 `Candidate` 值为 `null`，其余字节保持不变。协调器锁由现有 CLI 持有、adapter 锁由配置命令持有；保存原state、确定性 intent 与完成摘要，续跑只接纳证据顺序允许的原始前态/精确后态，完成后候选被重新写回时不重放。
- 本地 `host.py` 与之前安装包记录的 helper SHA `b963422d…fd88b27` 一致；源码 `host.py:897` 是组合条件 `probe("/api/health",200) && probe("/__updates/status",404)`，`probe()` 对两域逐一请求、禁用代理/跳转，单次超时6秒。旧脱敏回执只证实 `gateway-audit` 在此行拒绝，没有保存分别的HTTP状态、连接/证书异常或失败域，因此**具体子条件及原因仍未知**。新 Candidate 归档只解除进入网关adapter前的Candidate拦截，不能修复这项后续健康探针；不以域名/DNS推断替代诊断，也没有重试生产。
- 新增投影边界、签名清单/sidecar、审批字段唯一性/时限、证据崩溃点及 HTTP 不可调用等测试源码。最初仅查 PATH/常见目录时误判没有 Go；随后从 GoLand 配置发现本机 E 盘 Go 1.26.3 SDK。首轮新测试于22:26失败，原日志保留；定位为测试夹具/预期错误（空 map 被 `omitempty` 省略、同版本用例实际是更高版本），修正后于22:28全包通过；最后补充同版本异构候选负例后，22:48再以 `-count=1` 通过。`gofmt -d` 无差异，22:49 `go vet ./...` 通过，Linux/amd64 测试二进制交叉编译和 updater 静态构建通过。更新器发布Python门禁首次因 subprocess 找不到 `gzip` 报1项错误；保留原结果后，在进程启动Python后只为子进程加入已安装的 Git GNU 工具路径，原39项全部通过。细节、artifact 摘要及日志路径见[机器回执](candidate-migration-2026-12-10.json)。WSL预置 Linux 运行时的自定义发行版因其注册 VHD 路径不存在而无法启动，所以这里只声称 Linux 交叉编译，不声称 Linux 测试执行或容器验收。既有CI workflow要求 updater `go test ./...`，精确候选提交的远端CI仍待运行。
- 截至该记录：`git diff --check` exit 0（仅工作树行尾提示）；没有提交/推送/标签/CI查询/签名发行/部署。没有读取或写入生产state、没有对域名做任何查询或变更、没有触碰备份、镜像、恢复集、用户资料或DNS。19:28生产探针所见v0.1.36以及更早真实 `gateway-audit` 拒绝仍分别保持历史事实；这项本地候选不解决后者，也不代表线上“不再需要重登”已生效。整套API旧失败标记仍未分类，完整复跑仍是中断状态。

因此本地实现及测试已通过，但**远端精确 CI、Linux 测试实际执行、签名发布和生产双域接纳均未完成**；不能把临时本机构建当作可部署工具包。下一步须在精确提交运行其远端发布/资格门禁，先解决并记录两域组合健康探针的具体失败子条件，再由运维按签名流程审查和发布。此命令当前不可在生产执行；认证修复也尚未部署。

**23:36北京时间同一工作树复跑：** 基线仍为 `9182f32ce036ce16a4d4849101d6638e7b0b448d`，API 专项三模块 **46 passed**（23:08:23.926–23:09:25.219 +08:00）；Web `lint`、`typecheck` 均 exit 0（23:09:48.012–23:11:22.890）；更新器 Python 门禁 **39 passed**（23:14:45.389–23:14:48.000）；Go 1.26.3 `go test -count=1 ./...`、`go vet ./...` 及 Linux/amd64/CGO=0 静态构建均 exit 0（23:07:48.014–23:07:52.604）。实际挂载的组件在本机 Chromium 合成 API 下5场景通过（23:15:09.658–23:15:21.580），覆盖正常显式确认流程及旧API在ticket/prepare阶段拒绝时不继续提交；这不是生产浏览器或真实更新。七个代码文件差异快照 SHA-256 为 `cdd2f94607e6b817822310813bda5bb426df7a7a2901c11994d271f6703b6a25`；原始日志、截图和报告位于 `E:/chat-reader-temp/admin-update-flow-20261210-2301/`。完整API套件、精确远端CI、Linux实际运行、签名发行和生产操作仍未完成；旧全量失败标记仍未分类。
