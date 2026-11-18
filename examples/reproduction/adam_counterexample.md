# 可审核案例：Adam 周期凸反例

来源：Reddi, Kale, Kumar，*On the Convergence of Adam and Beyond*，ICLR 2018，arXiv:1904.09237。

这是论文第3节与附录A反例的有限步数复现，并加入第4节Algorithm 2 AMSGrad对照；不是Figure 1或MNIST/CIFAR实证的完整复刻。

论文提供：约束区间[-1,1]；周期梯度(C,-1,-1)，C>2；beta1=0，beta2=1/(1+C²)；x1=1；alpha_t=alpha/sqrt(t)，alpha<sqrt(1-beta2)。按论文分析形式，不作bias correction，不加epsilon。

本项目预先固定：C=3、alpha=0.5、3000步。上述三个具体值是审核的实验设计选择，不是作者报告的Figure 1参数。对照顺序为SGD基线、Adam、AMSGrad、去除最大历史二阶矩的消融。

独立验证端使用周期梯度EMA的闭式表达式，不调用实验生产函数；重新计算投影轨迹、逐步损失及平均遗憾。有限轨迹不能证明渐近收敛定理，也不能外推Adam在其他问题上的性能。

原文定位：PDF物理页3（更新式及无去偏脚注）、4（反例）、5（Algorithm 2）、10（附录A初值及步长条件）。

[公开论文PDF](https://arxiv.org/pdf/1904.09237)
