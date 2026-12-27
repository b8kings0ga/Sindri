# Sindri

Sindri 是一个本地优先的 **prompt-to-product** 系统：把自然语言产品需求逐步转换为可检查、可回滚、可制造的工程产物。

```text
prompt
  -> Agent writes product.sindri.yaml + model.py
  -> Sindri parser resolves Assets and shared interfaces
  -> one-step linked generation
  -> structure / electronics / BOM / assembly / 3D / FEM
  -> unified Viewer and downloadable design package
```

当前包含八个模块：

- [`modules/component-assets`](modules/component-assets)：维护统一、不可变的电子与机械 Asset 仓库，提供硬约束搜索、来源采集、版本刷新和完整性校验。
- [`modules/cad`](modules/cad)：内嵌固定版本的 text-to-cad `cadpy` 核心，受限执行 `gen_step(params)`，生成装配级及逐零件 STEP/STL/3MF/快照、GLB、拓扑、检查报告和哈希清单。
- [`modules/3d-printing`](modules/3d-printing)：消费已验证的 CAD manifest 与逐零件 STL，生成 Bambu 原生多板 project 3MF，执行真实切片、材料/板面检查，以及带人工安全门禁的本地打印。
- [`modules/electronics-planning`](modules/electronics-planning)：从项目规格生成原生逐引脚电路数据、低压系统架构、元器件 BOM 与验证报告。
- [`modules/firmware`](modules/firmware)：离线构建锁定版本的 ESP32 固件，生成逐文件哈希证据，并通过一次性审批绑定准备数字 HIL；实体传输层默认关闭。
- [`modules/structure-planning`](modules/structure-planning)：验证 Agent 明确设计的非人体承载 Asset 装配，并确定性导出 CAD、BOM、排料、装配步骤及 FEM 输入；不负责从家具参数猜测梁和角码布局。
- [`modules/fem`](modules/fem)：结构输入校验、弹性分析、连接需求检查，以及 JSON/HTML/proof-load 报告。
- [`modules/space-reconstruction`](modules/space-reconstruction)：校验 iPad 不可变扫描包，用 Open3D 做 confidence 过滤、TSDF 融合、RANSAC 平面提取，并输出现场空间 DSL、GLB、覆盖与证据索引。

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

## 工具与统一 Viewer

Sindri 本身不做项目管理。Codex 或其他 Agent 负责理解 prompt、拆解工作、提出问题和协调不同工程能力；Sindri 只提供可发现的模块工具、统一 Viewer、工件完整性检查与制造安全边界。CAD 生产核心来自固定提交的 text-to-cad；Sindri 继续拥有产品接口传播、Asset 锁、证据索引和打印安全。根 Viewer 提供产品级快速预览，并直接把已登记、已验哈希的 STEP 交给同版本 text-to-cad CAD Viewer 完成深度审阅，不复制其完整工作台状态。

仓库内 Skill 位于 [`.agents/skills/sindri`](.agents/skills/sindri/SKILL.md)。Agent 的主要产物是短小、可审查的 `projects/<slug>/product.sindri.yaml`，以及需要定制打印件时的项目级 `model.py`；Sindri 负责解析 DSL、锁定中央 Asset、编译产品系统关联、执行模块并把结果送入 PWA Viewer。schema v3 可选增加 `systems.firmware`；schema v2 项目保持兼容。

```bash
# 直接打开最近更新的产品 Viewer，或指定一个项目
npm run sindri -- open
npm run sindri -- open electronic-standing-desk
npm run sindri -- build electronic-standing-desk --open
npm run sindri -- scan pair electronic-standing-desk
npm run sindri -- scan import electronic-standing-desk path/to/capture.sindriscan
npm run sindri -- scan reconstruct electronic-standing-desk <capture-id>
npm run sindri -- plan electronic-standing-desk
npm run sindri -- generate electronic-standing-desk

# 电子元器件必须先搜索中央 Asset 仓库；缺失时才进入采集流程
npm run sindri -- asset search '{"category":"motor-driver","interfaces":["step-dir"]}'
npm run sindri -- asset show analog-devices.tmc5160a-reference-driver@1.0.0
npm run sindri -- asset validate
npm run sindri -- asset acquire path/to/source-spec.json
npm run sindri -- asset search '{"category":"extrusion-profile","series":"3030"}' --domain mechanical
npm run sindri -- asset validate --domain mechanical
npm run sindri -- preset list
npm run sindri -- preset show sindri.furniture.euro30-birch-cost-first@1.0.0
npm run sindri -- asset coverage projects/<slug>/inputs/assembly.yaml

# 查看和校验工具模块
npm run sindri -- module list
npm run sindri -- module show engineering.fem
npm run sindri -- module validate
npm run sindri -- doctor cad-viewer --install

# 调用 manifest 中声明的安全工具命令
npm run sindri -- tool run engineering.fem validate -- model.yaml
```

Viewer 地址为 `http://localhost:3000/?project=<slug>`，默认进入“总览”。页面没有顶部栏，底部 Dock 固定提供“总览、现场空间、整体工程、元器件、3D 打印、装配与文件”六个全屏视图；可用 `view=summary|site|engineering|components|printing|assembly` 直接打开任一视图。同一个已运行的 Viewer 可以通过 URL 切换产品，不需要重启服务。三维、电路和 FEM 组件只在对应视图按需加载。`sindri open` 会在服务尚未运行时自动启动根 Viewer，并启动或复用固定 `0.3.11` 的完整 text-to-cad CAD Viewer。打印页直接汇总真实切片的工程实例、板数、时间与耗材，并可从零件卡定位装配预览。只有在 STEP、拓扑 GLB、CAD manifest、inspection 与快照形成一致的哈希证据包后才显示“打开完整 CAD 工作台”；工作台 URL 使用仓库相对目录，不暴露本机用户路径，越出仓库的工件不会获得入口。原版工作台负责文件树、拓扑选择、引用复制、视角球、截图/标注、显示、剖切和爆炸图。`doctor cad-viewer --install` 会把已安装的固定运行时物化到仓库忽略的 `runtime/` 缓存，避免依赖一次性的外部路径。

## iPad 现场扫描

原生 iPadOS 17 工程位于 [`apps/sindri-scan`](apps/sindri-scan/README.md)，直接使用 ARKit，不依赖 RoomPlan。App 用同一个 ARSession 保存 30 fps HEVC、10 fps JPEG/Float16 深度/UInt8 confidence、内参、位姿、tracking、plane anchors 与带分类 mesh。Viewer 的“现场空间”页生成 10 分钟一次性二维码；上传支持分文件断点续传和逐文件 SHA-256 校验，也可通过 Files/AirDrop 离线导入。

扫描原始包不会进入 Git，人工修正写入独立 `confirmations.json`。`space.sindri.yaml` 是产品 Site 上下文，不是第四个制造系统；其 fingerprint 改变会先标记结构，再通过现有接口传播到电子和打印系统。未确认墙宽、深度、层高、踢脚线、障碍和固定面时，结构仍可生成概念 3D，但采购明确保持 `UNVERIFIED_DO_NOT_ORDER`。

`build` 是 prompt-to-product 主入口。它读取 `product.sindri.yaml`，将 `structure`、`electronics`、可选 `firmware` 与 `printing` 共享的 interface 编译成显式输入与两两关联；任一系统源文件、共享数值或 Python 模型改变后，同一次 `build` 会把直接变化标记为 `CHANGED`，把关联方标记为 `LINKED_UPDATE`，并重新生成全部关联工件。打印链分为 `printing-cad` 与 `printing`：前者由 `engineering.cad` 生成装配包与逐零件工件，后者验证全部哈希与数量，将 STL 实例按数量交给 Bambu Studio 排板、切片并导出原生 project 3MF。固件 `build` 只生成软件工件；烧录、引脚驱动和恢复命令始终保持独立 `physical` 审批。PWA 总览展示产品系统、共享接口、更新传播和 Asset 锁。

`projects/<slug>/project.json` 只是 Viewer 的资料与证据索引，不是 Sindri 的任务数据库。编译后的 `.sindri/generate.json` 是有限工具计划，`.sindri/product-ir.json` 是可检查的三系统关系图，两者都可以随时从 DSL 重建。旧项目仍可直接使用手写 `generate.json` 的 `plan` / `generate` 路径。电子设计先按硬约束搜索 `assets/electronics/catalog.json`；机械结构使用 `assets/mechanical/catalog.json`。项目必须锁定明确的 `assetId@revision`，生成全程离线，缺失 Asset 会返回 `MISSING_ASSET`，不会虚构厂商或 MPN。

`build` 和 `generate` 在 stderr 实时报告各生成步骤的进度与耗时，最后的 JSON 包含逐步耗时和计划、证据登记等阶段的计时。DSL 构建确认全部工件路径并计算大小与 SHA-256 后，才提交新的 Viewer 索引。重试时，系统变更以最近一次发布到 Viewer 的产品图为基准。

通用 `tool run` 只执行 `read` 和 `artifacts` 命令。任何 `physical` 命令都会在启动前被拒绝；实体打印只能进入 3D 模块自身的 nonce、工件哈希、打印机/AMS preflight 与人工确认状态机。

## 3D 模块

```bash
npm install
npm run 3d:setup
npm run 3d:dev
npm run cad:test
npm run cad:publish -- modules/cad/models/model.py --label enclosure-v2
```

推荐使用 `npm run sindri -- open [project]` 打开统一工作台。CAD 生成与发布见 [`modules/cad/README.md`](modules/cad/README.md)；切片和实体打印安全边界见 [`modules/3d-printing/README.md`](modules/3d-printing/README.md)。

## 结构规划模块

新结构项目由 Agent 写出精确的 `assembly.yaml`：每根梁、每块板、每个角码方向、紧固件数量和装配顺序都显式声明。默认 Preset 锁定 3030 槽 8、18 mm 桦木海洋板、成本优先、本地 Asset 优先，并在有电子需求时优先研究兼容 ESP32。`build` 只做 Asset 哈希与兼容性验证、几何检查、排料、CAD、BOM、装配和 FEM 导出；不提供从家具参数猜布局的公共命令。

```bash
cd modules/structure-planning
uv sync
uv run sindri-structure validate examples/equipment-stand.yaml
uv run sindri-structure optimize examples/equipment-stand.yaml \
  --catalog catalog/common-t-slot-demo.yaml --out artifacts/demo
uv run sindri-structure optimize-assembly ../../projects/<slug>/inputs/structure.yaml \
  --out artifacts/<slug>/generated
uv run sindri-structure build ../../projects/<slug>/inputs/assembly.yaml \
  --out artifacts/<slug>/generated
```

通用优化命令仍可用于独立的候选筛选；产品级配方默认调用显式 `build` 并导出完整文件集。任何生成命令都不会自动启动实体打印。

## 验证

```bash
npm run module:validate
npm run lint
npm test
```

`npm test` 依次覆盖 manifest/CLI、中央 Asset 仓库、受限 CAD 运行器与 cadjs、电子生成、结构规划、根 Viewer、打印门禁，以及 FEM 分析模块。
