# AI 设计工坊（ai-design-studio）

一个给 AI Agent（Claude Code、Codex 等）用的通用 CAD Skill：让零基础用户把一句话想法、草图、STEP、DXF 或网格模型，按真实工业流程做成能交付的成品——3D 模型、国标工程图（DXF/PDF/PNG/网页预览）、工艺检查报告、渲染图。

适用领域：塑胶件（注塑）、钣金件、机加工件（轴、板、支架）、现成零件出图与对比、3D 打印小物件、室内/店铺布局、产品渲染。

## 设计思路

四层，越往下越通用，越往上越贴近业务：

```
SKILL.md                入口：按"输入 × 目标"分流，只读需要的说明书；总规则
references/*.md         领域说明书（岗位说明书）：Agent 照着自己干，不附包办脚本
standards/*.yaml        规则包（数据）：制图国标、注塑、钣金、机加工、3D 打印、室内布局，每条带标准号/出处
scripts/cadkit/         原子工具库：读写、测量、检查、出图、制图合规检查、预览、证据、报错
```

- **工具只是量具和笔**：看懂零件、定视图和尺寸、写结论由 Agent 做。
- **证据链**：每个工具输出统一证据 JSON（输入文件哈希、单位、数值、测量方法），图上每个数字都能追溯；结论分"已确认 / 推导 / 假设 / 待确认"。
- **不编造规格**：材料、公差、粗糙度没给就写待确认；规则包里查不到原文的条目标 `verified: false`。
- **出图三道关**：反读核对 → 制图合规检查（0 error）→ 独立审图（另派子智能体只看图纸、模型和审图清单）。
- **报错三类**：输入不对 / 目标不支持 / 缺依赖，并给出下一步。

## 安装

需要 Python 3.10+（Windows / macOS）。渲染另需 Blender（可选）。

```
python scripts/setup_env.py          # 在 ~/.ai-design-studio/venv 装 build123d、ezdxf、trimesh、pyyaml 等（约 300 MB）
python scripts/setup_env.py --check  # 体检
```

之后都用 `setup_env.py` 打印的那个 Python 运行脚本。把整个文件夹放进 Agent 的技能目录（如 `~/.claude/skills/ai-design-studio/` 或 Codex 的 skills 目录）即可被自动发现。

## 常用命令

```
python scripts/cadkit_cli.py inspect summary 零件.stp [--flip] --json 证据.json   # 测量
python scripts/cadkit/check.py draft 外壳.step --pack injection-molding --pull 0,0,1 --json 证据.json   # 工艺检查
python scripts/cadkit_cli.py check-drawing 工程图.dxf --json 合规.json            # 制图合规检查
python scripts/regress.py [--quick]                                                # 一键回归
```

## 回归

`scripts/regress.py`：单元测试（`scripts/cadkit/tests`）+ 店铺全流程自检（`self_test.py --no-render`）+ 现场出图合规检查 + 规则包格式校验，全部通过退出码 0。

## 现状与后续

已完成与尚未完成的能力见 `SKILL.md` 末尾"后续补充"。

## 致谢与第三方

- 设计思路参考了 [REA](https://github.com/morluto/rea)（MIT）的 Skill 组织方式（按输入分流、原子工具、证据分级），未使用其代码与文字。
- 运行依赖由 `setup_env.py` 从 PyPI 安装，不随本仓库分发：build123d（Apache-2.0）、OCP / OpenCASCADE（LGPL-2.1 with exception）、ezdxf（MIT）、trimesh（MIT）、PyYAML（MIT）、matplotlib（PSF-based）、Pillow（MIT-CMU）。
- ISO 工程字体 [osifont](https://github.com/hikikomori82/osifont)：由 `setup_env.py` 下载 `osifont-lgpl3fe.ttf` 到 `~/.ai-design-studio/fonts/`（不随本仓库分发），许可 GNU LGPL v3 + 字体例外（font exception，用它渲染的图纸不受 LGPL 约束）。本机没有 isocpeur 时 PNG / PDF 用它渲染，DXF 样式里仍写 isocpeur.ttf；下载失败则退回 Arial。
- 规则包中引用的标准条文只摘录数值与条款号，标准全文版权归原发布机构。

## 许可

版权所有，保留一切权利（见 `LICENSE`）。
