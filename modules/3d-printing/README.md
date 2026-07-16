# Sindri 3D Printing

Sindri 的 3D 制造模块。它把产品约束落到参数化 `build123d` 源码，再生成可观察、可回滚并经过真实切片验证的制造工件。

## 能力边界

```text
product constraints
  -> cad/model.py
  -> AgentCAD immutable version
  -> STEP + STL + GLB + 3MF
  -> A1 mini orientation/support optimization
  -> gcode.3mf + SHA-256
  -> human approval
  -> upload / print / monitor
```

- `cad/model.py` 是几何源文件。
- `server/cad-core.mjs` 发布不可变版本并调用 Bambu Studio 验证。
- `server/print-core.mjs` 负责候选优化、状态机、AMS 白名单和批准门禁。
- `server/bambu-mcp-client.mjs` 负责 Keychain、FTPS、MQTT 和摄像头适配。
- `app/` 是只显示模型、板面与打印状态的本地 Viewer。

## 本地运行

从 Sindri 根目录执行：

```bash
npm install
npm run 3d:setup
npm run 3d:dev
```

Viewer 位于 <http://localhost:3000>，控制面默认只监听 `127.0.0.1:8789`。

## 生成模型

编辑 `cad/model.py` 后：

```bash
npm run 3d:publish -- "short-label"
```

每个版本输出 STEP、STL、GLB、A1 mini 3MF、预览图和几何/切片验证。生成目录与运行任务均被 gitignore。

## 配置 A1 mini

```bash
npm run print:import-studio -- 192.168.x.x
# 或
printf '%s' "$ACCESS_CODE" | npm run print:setup -- 192.168.x.x SERIAL
```

IP 与序列号保存在 `~/.config/sindri/3d-printing/printer.json`；访问码只保存在 macOS Keychain 的 `Sindri 3D Printing A1 mini` 服务中。

物理打印必须经过准备、确认单和一次性批准；重新切片、文件变化、AMS 变化、打印机忙或批准过期都会阻止启动。普通 TPU/TPE、PVA 与高磨蚀材料禁止通过 AMS Lite。
