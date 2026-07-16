# Sindri

Sindri 是一个本地优先的 **prompt-to-product** 系统：把自然语言产品需求逐步转换为可检查、可回滚、可制造的工程产物。

```text
prompt
  -> product constraints
  -> CAD / electronics / BOM modules
  -> validation and manufacturing artifacts
  -> human approval
  -> fabrication
```

当前包含两个模块：

- [`modules/3d-printing`](modules/3d-printing)：参数化 CAD、实时 3D Viewer、不可变版本、A1 mini 板面优化、Bambu Studio 切片验证，以及带人工安全门禁的本地打印。
- [`modules/fem`](modules/fem)：结构输入校验、弹性分析、连接需求检查，以及 JSON/HTML/proof-load 报告。

## 模块约定

每个模块通过 `sindri.module.json` 声明：

- 接收的产品约束；
- 产生的工程与制造工件；
- 必须通过的验证；
- 是否包含需要人工批准的外部副作用；
- 供 Sindri 编排器调用的命令、工作目录、副作用等级和本地接口。

后续 BOM、电子系统开发与其他制造能力放在独立的 `modules/<capability>` 中，通过工件和约束组合，而不是共享隐式运行时状态。

模块命令使用 `argv` 数组描述，并声明以下副作用等级：

- `read`：只读检查或状态查询；
- `artifacts`：允许生成本地工程工件；
- `physical`：涉及实体世界，通用编排器拒绝执行，必须进入模块自身的人工安全状态机。

## Agent 编排

Sindri v0 不替 Agent 自动规划产品。Codex 或其他 Agent 负责理解 prompt、选择模块和决定步骤；Sindri CLI 负责保存可审计的产品/run 记录并执行非物理命令。

```bash
# 查看和校验能力模块
npm run sindri -- module list
npm run sindri -- module show engineering.fem
npm run sindri -- module validate

# 创建可提交的产品规格与一次 run
npm run sindri -- product create desk-bracket --prompt "设计一个桌边支架"
npm run sindri -- run create desk-bracket

# 执行模块命令；额外参数放在 -- 后
npm run sindri -- run command desk-bracket <run-id> engineering.fem validate -- model.yaml

# 对仓库内已生成的工件计算 SHA-256 并加入 run
npm run sindri -- run artifact desk-bracket <run-id> \
  --module engineering.fem --type report.fem_json --path modules/fem/artifacts/report.json

npm run sindri -- run close desk-bracket <run-id> --status completed
```

产品规格保存在 `products/<slug>/product.json`，运行记录保存在同目录的 `runs/`。这些 JSON 可以提交；大型 CAD、切片和分析输出继续留在被忽略的模块工件目录中，由仓库相对路径与 SHA-256 引用。

## 3D 模块

```bash
npm install
npm run 3d:setup
npm run 3d:dev
```

打开 <http://localhost:3000> 查看实时板面。详细工作流见 [`modules/3d-printing/README.md`](modules/3d-printing/README.md)。

## 验证

```bash
npm run module:validate
npm run lint
npm test
```

`npm test` 依次覆盖 manifest/CLI、3D Viewer 与打印门禁，以及 FEM 分析模块。
