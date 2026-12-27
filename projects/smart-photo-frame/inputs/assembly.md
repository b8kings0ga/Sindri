# 联网智能相框装配说明

状态：`GENERATED_UNVERIFIED`。本文件不构成采购、打印、通电或量产批准。

## 1. 采购与首件测量

1. 只能采购电子 Asset lock 中的准确型号；任何替代屏幕、主控、存储卡或电源都必须先建立新的中央 Asset 修订并重新构建。
2. 到货后核对 Waveshare 外壳的 274.118 × 187 × 19.6 mm 包络、安装孔、HDMI、Power Only 和 OSD 按键位置；该尺寸来自 2026-01-16 官方 DXF/PDF。
3. 核对 Raspberry Pi Zero 2 W with headers 的 65 × 30 mm 板框、microSD、mini-HDMI、micro-USB 和 GPIO17 可维护空间。
4. 在首件测量完成前，不得把 CAD 中的槽位和包络标记为 VERIFIED。

## 2. 软件介质准备

1. 使用 Raspberry Pi Imager 写入 64-bit Raspberry Pi OS Lite，并在 Imager 中设置主机名 `sindri-frame`、家庭 Wi-Fi 和独立管理账号。
2. 不得把 Wi-Fi 密码、SSH 密钥、配对码或私人照片写入仓库或 Viewer 工件。
3. 按 `software/README.md` 安装锁定依赖、systemd unit 和最小权限 polkit rule。
4. 首次启动前保持显示器触摸 USB 断开；仅连接 HDMI、5V 和实体按键。

## 3. 低压线束

1. MEAN WELL 适配器必须保持在相框外，框内只能出现 5V SELV。
2. 5V 输入进入分配线束后分别经过 1A 显示器支路保护和 2.5A 主控支路保护；两支路共地。
3. 在连接负载前，用万用表确认两支路极性、空载电压、保险规格和无短路。
4. GPIO17 使用内部上拉：按钮常开触点一端接 GPIO17，另一端接 GND。
5. 所有线缆在进入后舱前设置应力释放，不得压住 microSD 或遮挡散热孔。

## 4. 外观与打印件

1. 实体打印只能通过 3D 模块的哈希、实时打印机/AMS 预检、一次性 nonce、平台清空确认和人工批准流程启动。
2. 横屏支架、竖屏支架和控制器后舱分别打印；不可把两个支架同时装到显示器上。
3. 将控制器后舱固定在屏幕后部，保留 microSD、mini-HDMI 和电源维护间隙。
4. 横屏使用 landscape stand，竖屏使用 portrait stand；在防滑脚安装后进行轻推稳定性测试。
5. 自粘木皮仅贴在显示器原有黑色面框上，不覆盖显示区、螺钉、OSD 按键、散热孔或接口。

## 5. 首次通电与验收

1. 先单独验证显示器和主控，再连接完整分配线束；记录空载、轮播和上传时的 5V 电压与支路电流。
2. 屏幕出现六位配对码后，用同一家庭局域网内的手机打开 `http://sindri-frame.local:8787`。
3. 完成配对、上传、删除、横竖旋转、断网播放、恢复访问和长按安全关机测试。
4. 连续运行 24 小时并记录 CPU 降频、应用重启、文件损坏、外壳温升和显示异常。
5. 只有验收清单全部由人工签署后，才能把对应验证状态从 `GENERATED_UNVERIFIED` 更新为 VERIFIED。
