# WROOM-32D 一体无线节点 · Rev A

## 裸板打样

- PCB 板框 28 × 30 mm。双层 FR-4，建议厚 1.6 mm、外层 1 oz。
- 顶面贴件。J1、J2 是 2.54 mm 间距的通孔。J3 是顶面 6 个直径 1.65 mm、间距 2.54 mm 的弹簧针触点，无钻孔。经常压接时可优先选沉金表面处理。
- U2 的天线朝 PCB 上沿，伸出板框 6.3 mm。装好模组的整体平面占位为 28 × 36.3 mm。
- 裸板使用 Gerber/钻孔压缩包。F.Paste 是顶层钢网数据，按需报价。

## 装配和接线

| 位号 | 器件或连接 |
| --- | --- |
| U1 | AP2112K-3.3TRG1，SOT-23-5 |
| U2 | ESP32-WROOM-32D，拆机模组由客户提供。按封装方向装配，中央接地焊盘 39 需要回流焊接 |
| C1、C2、C4 | 1 µF、10 V 或以上，X5R/X7R，0805 |
| C3 | 10 µF、10 V 或以上，X5R/X7R，1206 |
| R1、R2 | 10 kΩ，0805 |
| J1 | BAT+、GND，单节带保护的 21700 |
| J2 | 3V3、GND、GPIO18、GPIO19、GPIO21、GPIO22 |
| J3 | VBAT、GND、TX0、RX0、EN、IO0，顺序按顶视图从左到右 |

底座 UART 用 3.3 V 逻辑，TX/RX 交叉。底座从 VBAT 供电时拔下电池。首次上电使用限流电源。低电量下无线发射供电稳定性、拆机模组焊接和天线性能需要在样板上验证。

KiCad 9.0.2 原理图 ERC、PCB DRC、原理图与 PCB 网络一致性检查均为零项违规。当前供少量样板打样。

[ESP32-WROOM-32D 数据手册](https://www.espressif.com/sites/default/files/documentation/esp32-wroom-32d_esp32-wroom-32u_datasheet_en.pdf) · [AP2112 数据手册](https://www.diodes.com/datasheet/download/AP2112.pdf)
