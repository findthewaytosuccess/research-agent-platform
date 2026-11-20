# 单变量回归的截距约束

导入本目录的 `reproproof.plugin.json`，选择任务 `repo_line_fit`。将 `source.txt` 作为来源文档，绑定一个数值自变量列和一个响应列。CommonJS 入口 `main.js` 导出 `predict(train, x)`，其中 `train` 是按原顺序排列的非空数值对数组，`x` 是待预测特征数组。两组预测保持输入顺序，单位与响应列相同。

| 方法 | 拟合式 | 适用的物理假设 |
|---|---|---|
| `ols_intercept` | 最小化 Σ(yᵢ−a−bxᵢ)² | 零输入时允许存在背景响应 |
| `ols_origin` | 最小化 Σ(yᵢ−bxᵢ)² | 原始坐标中的零输入对应零响应 |

第一种方法先减去首个训练特征，以减轻坐标偏移造成的浮点消减，再调用上游求解器。训练特征恒定时，取零斜率和训练响应均值。第二种方法将特征除以训练特征的最大绝对值，在缩放后的坐标内计算斜率；所有特征均为零时选取零斜率。

**手算样例**　训练点 (1, 3)、(2, 5)，查询 x=3。自由截距直线为 y=1+2x，得到 7。过原点直线斜率为 (3+10)/(1+4)=2.6，得到 7.8。进入本目录后可运行以下命令核对。

```sh
node -e "console.log(require('./main').predict([[1,3],[2,5]],[3]))"
```

**软件来源**　Tom MacWright 及 simple-statistics 贡献者，版本 7.8.9，提交 `91a309a32e5cd132fdfce4062df32f1ba60b6a2a`。`linear_regression.js` 保留上游函数体，增加版权说明，并将 ESM 默认导出改为 CommonJS。原始源文件 Git blob 为 `b8a551a24835fadc501ac1a95da58d87269dc2c6`。完整 ISC 许可证见 `LICENSE.upstream` 及适配模块文件头。包装、数值平移与过原点基线由本包实现。[上游原始文件](https://github.com/simple-statistics/simple-statistics/blob/91a309a32e5cd132fdfce4062df32f1ba60b6a2a/src/linear_regression.js)
