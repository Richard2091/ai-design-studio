# 证据 JSON、四栏报告、报错与退出码

**什么时候读**：写任何交付报告之前；工具报错之后；要把图上数字追溯到来源时。
**规则包 / 工具**：`cadkit.evidence`（证据格式，字段说明见该模块文档串）、`cadkit.errors`。

## 证据 JSON 字段

每次工具调用（加 `--json 路径`）写一份，格式 `cadkit.evidence/1`：

| 字段 | 含义 |
|---|---|
| `tool`、`tool_version`、`created` | 哪个工具、哪个版本、何时 |
| `inputs` / `outputs` | 输入和产出文件，带 `role`、`path`、`sha256`（模型改过就对不上，能发现图和模型不同步） |
| `params`、`units` | 调用参数（能复现）、单位（mm、deg） |
| `summary` | 一句话结论，先看这个 |
| `measurements[]` | 每个数字：`id`（M001…）、`name`、`value`、`unit`、`method`（怎么量的）、`basis`、`source`（面号/剖面/射线） |
| `issues[]` | 检查类问题：`level`（error 必须修 / warning 判断 / info 提示）、`code`（规则 id）、`message`、`rule`（标准出处）、`where`、`next_step` |
| `coverage` | 查了什么、没查什么；否定结论必须写搜索边界 |
| `status` | `ok` / `issues` / `error`；`error` 里有 `category`（input / unsupported / dependency）、`message`、`next_step` |

`basis` 四类：`confirmed` 已确认（用户给的，或模型直接量到的）、`derived` 推导（由已确认值算出）、`assumed` 假设（你替用户选的）、`pending` 待确认。图上带 `src=` 的数字对应证据里的 measurement id。

## 四栏报告写法

先摘要（一两句：结论、要用户决定的事），再四栏，每栏一张小表：

| 栏 | 放什么 | 例 |
|---|---|---|
| 已确认 | 用户给的、模型直接量到的、检查实测的 | 外形 120×60×40（用户）；最小壁厚 1.8（check.wall M003） |
| 推导 | 由已确认值算出的 | 展开长度 86.4（板厚 1.5、K=0.33） |
| 假设 | 你替用户选的，用户不反对才算数 | 材料按 ABS 取规则；拔模按 1° 评价 |
| 待确认 | 缺少且不能编的 | 公差等级、粗糙度、表面处理、数量 |

每行写出处（证据 id、规则 id、用户原话）。检查结果另列 ✓/⚠/✗ 表，带规则 id、实测值、阈值、条款。`verified:false` 的规则命中，写"待核原文"。

## 三类报错与下一步

| 类别 | 例子 | 你怎么办 |
|---|---|---|
| 输入不对（InputError） | 文件不存在、STEP 里不止一个实体、参数越界、单位不明 | 看 `next_step`，改输入或问用户；别硬跑 |
| 目标不支持（UnsupportedError） | DWG、自由曲面雕塑、超出工具能力的装配 | 如实说边界，给替代（让用户另存 DXF、改用其他服务），别用近似结果冒充 |
| 缺依赖（DependencyError） | build123d / ezdxf / Blender / 字体没装 | 运行 `python scripts/setup_env.py`；Blender 缺就先给网页预览；字体缺会用后备字体并报 warning |

## 退出码

`0` 通过；`1` 检查出 error 级问题（不是工具坏了，是图或零件有问题）；`2` 输入不对；`3` 目标不支持；`4` 缺依赖。出错时 stderr 写"哪里不对 + 下一步"，给了 `--json` 也会写 `status=error` 的证据。
