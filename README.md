<div align="center">

# Google Family CRM

**本地优先、零依赖的家庭组拼车精算回本与风控退费看板**  
*Local-First Accrual MRR, Payback & Risk Exposure CRM for Family Plan Owners*

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-10B981?style=flat-square)](#架构与隐私承诺-architecture--privacy)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](https://opensource.org/licenses/MIT)
[![GitHub Stars](https://img.shields.io/github/stars/tanteSir/google-family-crm?style=flat-square&logo=github)](https://github.com/tanteSir/google-family-crm/stargazers)
[![X @buhekelelelele](https://img.shields.io/badge/X-%40buhekelelelele-000000?style=flat-square&logo=x&logoColor=white)](https://x.com/buhekelelelele)

专为 **Google AI Ultra / Pro 家庭组拼车车主** 打造，同样适用于 ChatGPT Team、Claude、Netflix、Spotify 等多周期合租管理。  
纯 Python 标准库驱动，无需 Node.js、无需 Docker、无需外部数据库，所有客户隐私与账本流水 100% 留存本机。

[核心痛点](#为什么普通记账表格算不清拼车账-why-spreadsheets-fail) · [快速体验](#30-秒快速启动-quick-start) · [功能全览](#核心功能模块-key-features) · [CLI 与 AI 联动](#命令行与-ai-自动化接入-cli--ai-agent)

</div>

---

<div align="center">
  <img src="docs/screenshots/dashboard-finance.png" alt="收支回本与封控看板 (Finance & Risk Dashboard)" width="100%" />
</div>

---

## 为什么普通记账表格算不清拼车账？ (Why Spreadsheets Fail)

用 Excel 或普通记账软件管拼车，几乎所有车主都会掉进两个**财务幻觉陷阱**：

1. **预收款当利润的“虚假暴富”**：收了几个季付、年付车友的钱，当月现金流看似大赚，实则背负了未来数月的履约成本；一旦遭遇官方风控翻车，账上利润瞬间不够退费。
2. **自然月统计的“月初清零”**：按每月 1 号～30 号硬切账期，导致每月 1 号利润归零，完全无法对齐每辆车真实的扣款账单日（如每月 9 号扣费）。

`google-family-crm` 用一套严谨的**权责发生制精算模型**，帮你算清随时撤退也能真正落袋的每一分钱：

| 核心精算指标 | 计算逻辑与风控价值 |
| :--- | :--- |
| **折算月净利 (MRR - 成本)** | 将月付 / 季付 / 年付客户统一按实际天数摊销折算为 **30 天 MRR**，扣除车次月订阅成本，实时透视每条线路与整体盘子的**真实稳态赚钱能力**。 |
| **当期车费回本进度** | 拒绝自然月一刀切，严格按每辆车真实的**计费起始日**滚动计算当期账单周期（如每月 9 号至下月 9 号），实时呈现当期已落袋进度、距回本差额及**预计回本日期**。 |
| **今日全封号应退敞口** | 按每位在车成员的 `已用天数 / 周期总天数` 逐日精算未消耗余值。一键看清全局或单车今日若遇极端封号需退还用户的总金额，并支持**一键复制「单车退款清算清单」**。 |
| **累计净利 (含风控与成本)** | $\text{累计净利} = \text{历史累计实收(已扣退款)} - \text{今日封号应退敞口} - \text{历史已开启计费周期的订阅成本}$。剥离预收泡沫，算出**今天立刻全员下车清算也能稳拿的真净利**。 |

---

## 30 秒快速启动 (Quick Start)

系统仅依赖 **Python 3.10+** 标准库，开箱即用。

### 1. 先看效果：一键体验脱敏演示看板（推荐）

无需录入任何数据，也不会污染你的正式账本目录（演示数据独立存放在 `./data-demo`）：

```bash
git clone https://github.com/tanteSir/google-family-crm.git
cd google-family-crm
python3 server.py --demo
```

打开浏览器访问 **`http://127.0.0.1:18765`**，即可交互式体验包含 **4 个车次、15 位模拟客户**（涵盖逾期、今日到期、季付、年付、退款下车等真实边界样本）的完整看板。

### 2. 正式投入使用

- **命令行启动**：
  ```bash
  python3 server.py
  # 默认监听 127.0.0.1:18765，可通过 --port 自定义端口：
  # python3 server.py --port 18800
  ```
- **macOS 零门槛启动**：  
  直接在访达（Finder）中双击项目根目录下的 **`start.command`**，脚本将自动启动本地服务并唤起默认浏览器（若默认端口被占用，将在 `18765-18785` 区间自动顺延）。

---

## 核心功能模块 (Key Features)

### 1. 收支回本 & 封控看板 (Accrual Finance & Risk Control)
- **多车型分层透视**：看板顶部支持 **全部车次 / 仅 Ultra / 仅 Pro** 一键切换分层统计，不同产品线的利润率与风险敞口互不干扰。
- **高频高效交互**：车次卡片支持**点击空白区域快速收起/展开**，以及全局一键「全部收起」，车队规模扩大后依然清爽易读。
- **单车灾难演练**：每辆车独立核算当期回本进度与应退敞口，真遇封车事故时可一键生成并复制该车全体成员的按天退费明细，体面高效处理售后。

### 2. 待续费智能催收 (Smart Renewal Reminders)

<div align="center">
  <img src="docs/screenshots/renewal-reminders.png" alt="待续费提醒与个性化话术" width="100%" />
</div>

- **到期分级预警**：自动筛选并高亮 **已逾期 / 今日到期 / N 天内即将到期** 的客户（默认提前 `3` 天预警，可在设置中自由调整）。
- **千人千面催费话术**：根据每位客户的微信昵称、谷歌邮箱、续费金额与计费周期，自动渲染个性化微信催收话术（支持自定义话术模板），支持单条一键复制或全量批量复制。
- **智能顺延一键续费**：收到转款后点击「一键续费」，系统按月 / 季 / 年 / 自定义天数自动顺延到期日——**智能区分「未到期无缝续延」与「逾期断档重启」**，绝不吞算或漏算天数。

### 3. 全量客户台账与多维检索 (Customer Directory)

<div align="center">
  <img src="docs/screenshots/customers-list.png" alt="全部客户台账与筛选" width="100%" />
</div>

- **清晰分列视图**：「谷歌邮箱」与所属「车次」独立分列展示，一眼核对占坑席位。
- **秒级检索过滤**：支持按邮箱、微信名、进粉渠道（如小红书、闲鱼、X 等）、车次状态多维组合筛选，找人查账一步到位。

### 4. 收款与退款风控流水账 (Audit-Ready Ledger)

<div align="center">
  <img src="docs/screenshots/ledger-history.png" alt="收款与退款流水记录" width="100%" />
</div>

- **全生命周期留痕**：完整记录每一笔初次上车、续费入账与中途退费。
- **负金额退款风控下车**：支持录入负金额退款流水并醒目展示红色「退款」徽章，系统将自动校准该客户的在车总实收并同步冲减全局应退敞口，确保每一笔进出账严丝合缝。

---

## 命令行与 AI 自动化接入 (CLI & AI Agent)

除了直观的 Web 看板，`crm.py` 本身就是一个功能完备的 CLI 工具，非常适合极客车主在终端批处理，或直接挂载给本地 AI Agent 实现半自动/全自动入账。

### 常用 CLI 速查

```bash
# 查看全局统计概览与财务精算报表
python3 crm.py stats
python3 crm.py finance

# 查看所有家庭组车次列表
python3 crm.py groups list

# 生成待续费客户清单及对应催收话术
python3 crm.py remind

# 新增上车客户
python3 crm.py add \
  --email "user@example.com" \
  --wechat "客户昵称" \
  --source "小红书" \
  --group "ultra-us-01" \
  --price 268 \
  --cycle "月付" \
  --first-date "2026-12-01"

# 老客户续费入账
python3 crm.py renew "user@example.com" --price 268 --cycle "月付"

# 批量导入历史客户 JSON（遇到重复邮箱自动跳过）
python3 crm.py batch-import customers.json --on-duplicate skip

# 手动导出兼容 Excel / Numbers 的 CSV 报表
python3 crm.py export-csv

# 写入演示数据（如需覆盖已有数据请追加 --force）
python3 crm.py seed-demo
```

### 微信流 & 本地 AI Agent 联动

仓库内置了经过实战打磨的场景提示词 **`prompts/wechat_scene_prompt.txt`**：
- 可直接接入微信消息流（如 `WeChatBridge`）或任意具备工具调用能力的本地 AI Agent（Claude Code / OpenClaw / Cursor 等）。
- 当收到客户的微信转账或含邮箱的聊天记录时，AI 可自动提取**谷歌邮箱、成交价格、付款周期、微信昵称**，并调用 `crm.py` 完成自动查重与入账；未确认的消息片段亦可通过 `inbox/` 目录沉淀并在前端浏览核对。

---

## 架构与隐私承诺 (Architecture & Privacy)

- **100% 本地闭源级隐私**：服务端严格仅绑定回环地址 `127.0.0.1`，无任何外网遥测、无云端同步、无第三方 CDN 强依赖。
- **零外部依赖，十年不腐**：后端仅使用 Python 3.10+ 标准库，前端为单文件原生 HTML/CSS/JS，彻底告别 `node_modules` 依赖地狱与版本废弃问题。
- **双重防丢与无缝导出**：
  - 每次数据变更自动在 `data/backups/` 下生成时间戳快照并轮转保留最近 **30 份**历史备份。
  - 每次写入自动同步生成带 **UTF-8 BOM** 头的 `data/customers.csv` 与 `data/renewals.csv`，使用 macOS Numbers 或 Windows Excel 双击直开永不乱码。

### 目录结构 (Project Layout)

```text
google-family-crm/
├── crm.py                        # 核心业务逻辑、精算引擎与 CLI 命令行入口
├── server.py                     # 零依赖本地 HTTP API 与静态资源服务 (仅监听 127.0.0.1)
├── start.command                 # macOS 访达双击自启动脚本（含端口冲突自动顺延）
├── web/
│   └── index.html                # 单文件前端交互看板（收支封控 / 催费 / 台账 / 流水）
├── prompts/
│   └── wechat_scene_prompt.txt   # 微信流 / 本地 AI Agent 自动解析入账系统提示词
├── inbox/                        # 待处理消息与半自动入账沉淀目录
└── data/                         # 本地账本存储目录（含自动备份 backups/ 与 BOM CSV 导出）
```

---

## 关注作者 & 赞赏支持 (Author & Support)

如果你觉得这个小工具帮你在拼车副业或合租管理中算清了每一分真实利润与潜在风险，欢迎在右上角点亮一颗 **Star**，也欢迎关注作者交流更多 AI 实战与独立开发工具：

<table align="center">
  <tr>
    <td align="center" width="260">
      <strong>微信公众号「AI忐忑先生」</strong><br /><br />
      <img src="docs/assets/wechat-official-qr.jpg" alt="微信公众号 AI忐忑先生" width="180" /><br /><br />
      <sub>分享 AI 实战、独立开发与实用效率工具</sub>
    </td>
    <td align="center" width="260">
      <strong>X (Twitter) <code>@buhekelelelele</code></strong><br /><br />
      <img src="docs/assets/x-qr.png" alt="X @buhekelelelele" width="180" /><br /><br />
      <sub><a href="https://x.com/buhekelelelele">关注 @buhekelelelele</a></sub>
    </td>
    <td align="center" width="260">
      <strong>请作者喝杯咖啡（微信赞赏）</strong><br /><br />
      <img src="docs/assets/wechat-reward-qr.jpg" alt="微信赞赏支持" width="180" /><br /><br />
      <sub>如果这个小工具帮你在拼车里算清了每一分利润与风险，欢迎点亮 Star 或赞赏支持</sub>
    </td>
  </tr>
</table>

---

## License

本项目基于 [MIT License](LICENSE) 开源发布，你可以自由地在本机使用、修改或二次开发。
