<img src="icon.png" width="96" alt="TBH小管家图标">

# TBH小管家（TBHButler）

TaskBarHero（TBH: Task Bar Hero）的 Windows 挂机助手，自动合成、存仓、腐蚀、开箱、切地图。

**[下载最新版 exe](https://github.com/xiao03335566/TBHButler/releases/latest)**（Windows 10/11 64 位，免安装）

> **基于 [buguniaoOVO/TBHHelper](https://github.com/buguniaoOVO/TBHHelper)（TBH助手，by 阿丸AWan）v1.4.3 二次开发。**
> 游戏内脚本的主体来自原项目；界面、防卡补丁、保护规则和测试是我写的。在这里提供打包好的 exe。
> 这是独立维护的版本，不是原作者的官方版本，用这个版本遇到的问题请在本仓库提 issue，别去找原作者。来源和许可见 [NOTICE.md](NOTICE.md)。

![下载量](https://img.shields.io/github/downloads/xiao03335566/TBHButler/total?label=下载量)

## ⚠️ 使用风险，先看这里

**账号风险。** 这是第三方自动化工具，会用 [Frida](https://frida.re/) 把脚本注入游戏进程，并调用游戏自己的函数。它不改伤害、掉率这类数值，但这不等于安全：

- 游戏文件里自带“检测到未授权程序”的提示文字，说明游戏有应对这类工具的准备。账号可能被限制或永久封禁，本项目没有、也不会提供任何防检测功能。
- **物品可能拿不回来。** 合成、腐蚀、制作会消耗物品，无法撤销。放进交易船的物品会转到 Steam 库存，并有冷却时间。第一次用请先把贵重物品锁定，检查每一项品级上限和保护选项，再点“开始”。
- **会关你的游戏和 Steam。** “游戏卡住自动恢复”默认开启：游戏报错关不掉时会重启游戏，20 秒没退出就强制结束；云存档上传失败时会让 Steam 正常退出再打开。不想要就在“设置”页关掉。
- **价格只供参考。** 市场价来自第三方网站，可能延迟或出错，由此造成的误合成、误上架由使用者承担。
- **游戏一更新就可能失效。** 目前适配 2026-12-24 的游戏版本（Steam build 27620430）。游戏再更新后如果日志提示“当前游戏版本未校验”，脚本不会动手，等本仓库出新版。
- 打包出来的 exe 可能被杀毒软件误报。

按原样提供，没有任何担保。使用即表示你自行承担账号、物品和存档的全部后果。仅供学习交流，请遵守游戏和 Steam 的规则。

## 功能

| 功能 | 说明 |
| --- | --- |
| 自动合成 | 9 件同品级合 1 件，装备、首饰、材料分别设最高品级。可要求同一物品等级，铭刻材料默认不参与 |
| 自己挑材料 | 游戏的自动填充选到要卖的材料时，改为从背包、仓库、材料箱里挑 9 个不卖的 |
| 自动存仓 | 定时存，背包满了立即存，材料先放材料箱；只存进已解锁的仓库 |
| 自动腐蚀 | 按类别设品级上限，按仓库占用或污染度触发，可保护灵魂石、供奉材料、杰克入场券、圣物 |
| 制作再腐蚀 | 把低品级的矿石、锭做成装备再腐蚀，默认关 |
| 制作丰饶灵魂石 | 空灵魂石和碎片够了就自动做，耗金币，默认开，可在“灵魂石”页关掉 |
| 自动开箱 | 自动开箱，并统计近 24 小时和累计的品质占比、珍品记录 |
| 公会祭坛 | 每 90 分钟（可调）看一次有没有 Boss；没打过的带一位公会成员的助战自动去打（可关），到领奖时间 1 分钟后自动领 |
| 自动地图 | 待在指定的瘟疫层，或按污染度在瘟疫和普通图之间切换，默认关 |
| 自动交易船 | 按最低在售价、有没有人求购、成交量筛选，放进游戏的交易船。**不会**替你在 Steam 市场出售。12 月 17 日以后的游戏版本还没适配，会强制关闭 |
| 保护能卖的物品 | 符合出售条件的物品不合成、不腐蚀，交易船关着也有效 |
| 卡住自动恢复 | 服务器报错关不掉、有箱子 20 分钟开不掉、或游戏窗口 2 分钟没有响应时，等云存档传完再重开游戏；2 小时最多 3 次 |
| 让开魔方 | 你开着魔方窗口时，脚本停下合成、腐蚀、制作和存仓，关上后继续 |


### 和原版的区别

- 去掉了打 Boss、南瓜灯峡谷、掉落预览、多开管理、内存清理；原脚本里的秒杀、无敌等开关启动时强制关闭。
- 解决原版越跑越卡的问题：原版每一帧都要进一次脚本，小管家只在真的有任务时才进。
- 合成、存仓、腐蚀不再互相抢物品；降低了操作魔方的频率。
- 只连本机的 `TaskBarHero.exe`，不支持 Sandboxie 多开。

每项功能的细节、实测数据和改动原因见 [说明.md](说明.md)。

## 下载和使用

1. 到 [Releases](https://github.com/xiao03335566/TBHButler/releases/latest) 下载 `TBHButler.exe`，放进一个可写的文件夹（别放 `Program Files`）。
2. 从 Steam 打开游戏并登录角色。
3. 关掉原版 `TBH助手.exe`，两个同时开会抢着操作。
4. 打开小管家，检查设置后点“开始”；想停就点“停止”。

设置、日志、掉落记录都保存在程序旁边。exe 没有数字签名，Windows 可能提示“未知发布者”；发布页写了 SHA-256，可以核对文件有没有被改过。只从本仓库下载。

顶部的「扫描额外随机等待」默认是 0～3 秒。每次安排常规扫描和空闲开箱检查时，各自随机多等一段时间。上限可设为 0～10 秒，设为 0 并点「保存并应用设置」即可关闭。连续开箱、忙时轮询和快速重试沿用原有间隔。

想沿用原版助手的设置，把它的 `auto_synthesis_config.json` 放到小管家旁边再打开。

程序会访问 `tbhindex.com`（市场价）和 `open.er-api.com`（汇率），不发送账号信息。日志和 `tbh_butler_tradeship.json` 里可能有 Steam ID 和物品编号，提 issue 前请先打码。

## 自己构建

需要 [Python 3.11 以上](https://www.python.org/downloads/)和原项目的 [TBHHelper v1.4.3](https://github.com/buguniaoOVO/TBHHelper/releases/tag/v1.4.3)（下载后解压），游戏内脚本会从原版 exe 里提取再打补丁。

```powershell
git clone https://github.com/xiao03335566/TBHButler.git
cd TBHButler
powershell -ExecutionPolicy Bypass -File .\build.ps1 -SourceExe "D:\TBHHelper-v1.4.3\TBH助手.exe"
```

把 `-SourceExe` 换成你解压出来的路径。完成后程序在 `dist\TBH小管家.exe`。

构建时会生成 `tbh_butler.js`，之后可以跑测试（都不碰真的游戏和 Steam）：

```powershell
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest test_restart.py test_stats.py
node --test test_*.js
```

`tbh_butler.js` 是生成的，不要直接改；补丁写在 `build_js.py` 里。

## 许可

我写的代码用 [MIT](LICENSE)。原项目代码、第三方组件和游戏内容不在此范围内，见 [NOTICE.md](NOTICE.md)。

感谢原作者阿丸AWan 的 [TBHHelper](https://github.com/buguniaoOVO/TBHHelper)。
