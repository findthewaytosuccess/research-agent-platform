# 从研究问题交付可复跑项目

在「深度研究 → 研究能力」导入 examples/research-orchestration 下的一个包目录，登记含数值特征和响应列的 CSV。公开输入可选 DeepSeek，私有材料必须使用已有本地模型。回到深度研究，选中「证据与实验工具协作」和数据表，输入问题及需要的实验产物。无需输入内部工具 ID。需要独立代码审查时勾选「对代码项目独立审查并复核修订」。

例如在已登记的 Nile 表上询问「以 year 预测 volume，适配已有最小二乘科研仓库，比较带截距和强制过原点模型。前 80% 行训练，其余行检验。交付可复跑项目、逐行预测和误差图。」展开结果中的实验步骤可见版本交接、数值、源码与下载链接。普通文献问答和原数值工具继续使用原入口。

```powershell
python scripts/setup_project_executor.py --install
python start.py serve --out runs/orchestration05-acceptance/web --port 8795
python scripts/replay_research_project.py --package runs/orchestration05-acceptance/web-project.zip
python scripts/replay_research_project.py --package runs/orchestration05-acceptance/web-project.zip --rerun
```

第一种复核根据包中原始预测独立评分。加 --rerun 会解包到新目录、从冻结模块执行，逐项比较预测并重算指标。重新研究会再次调用模型、可能得到不同源码。当前接口支持最多 5,000 行的一维数值回归项目、声明的方法集和 MAE/RMSE。通用 Python 仓库、任意训练环境、多维输入、GPU 训练及期刊原表复现仍需相应执行与评分适配。

评测使用 scripts/evaluate_orchestration.py 先 --data 冻结新目录，去掉 --data 执行，另以 scripts/report_project_evaluation.py 汇总。--dev 为三条开发研究，--confirmation 为预选的新数据确认套件。旧组 --baseline 指向本机 c0451bb 的独立解包目录。运行需要 statsmodels 公开数据分发中的原始表，本机直接读取已安装数据。评测的单臂单题、整批上限和题族、重复规则均存入 freeze.json。科研质量分项的自动检查覆盖数值方法、执行工件、目标交付及结果方向；人类专家评阅另记。

[能力包 SDK](SDK.md) · [代码职责映射](architecture.md) · [Pi 配置和用量](pi-integration.md)
